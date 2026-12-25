"""Schedule and run opt-in Library check-up audits through the shared writer."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.deep_check_facts import reading_seconds
from beatneat.application.folder_art import (
    FolderArtAuditService,
    FolderArtJournal,
    NoLibraryRootError,
    folder_finding,
)
from beatneat.application.folder_covers import FolderCovers
from beatneat.application.library_checkup import run_checkup
from beatneat.application.manifest_schedule import (
    ManifestCheckStateStore,
    ScheduleSettings,
    decide,
)
from beatneat.application.page_check_counts import (
    WRITTEN_FILES_TOOLS,
    PageCounts,
    album_duplicate_counts,
    artist_names_counts,
    backup_compare_counts,
    content_mismatch_counts,
    folder_art_counts,
    plex_artist_counts,
    written_files_counts,
    written_files_headline,
)
from beatneat.db.decode_verify_repository import DecodeVerifyStore, verification_key
from beatneat.db.library_checkup_repository import CheckupRepository
from beatneat.db.ui_state_repository import ToolAuditRepository
from beatneat.domain.plex_artist_repair import CLASSES as PLEX_ARTIST_CLASSES

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

OPERATION = "library.checkup.run"
STATE_FILE_NAME = "library-deep-checkup-state.json"
DEEP_AUDITS = (
    "cover_facts",
    "decode_verify",
    "backup_compare",
    "artist_names",
    "release_ids",
    "credits",
    "comment_frames",
    "content_mismatch",
    "folder_art",
    "plex_artists",
    "album_duplicates",
)
_FILE_READS = ("cover_facts", "decode_verify")
# A list of results is read this many at a time.
_PLEX_PAGE = 500
_ALBUM_PAGE = 100
_BACKUP_PAGE = 1_000
_NAMES_PAGE = 500
# The page of Folder artwork lists as many folders; it says how many it did not check.
_ART_FOLDERS = 5_000
_NAMES = {
    "cover_facts": "Read cover facts",
    "decode_verify": "Full decode check",
    "backup_compare": "Compare with backup copies",
    "artist_names": "Artist names",
    "release_ids": "Release IDs",
    "credits": "Credits",
    "comment_frames": "Copied comments",
    "content_mismatch": "Files named as another format",
    "folder_art": "Folder artwork",
    "plex_artists": "Plex artist items",
    "album_duplicates": "Duplicate albums",
}


def deep_schedule(settings: UserSettings) -> ScheduleSettings:
    value = settings.library_checkup_deep_schedule
    if value == "off":
        return ScheduleSettings(schedule="off")
    return ScheduleSettings(schedule="weekly", day="sunday", time=value)


def _accepted_run_id(document: Mapping[str, Any]) -> str | None:
    run_id = document.get("run_id")
    if (
        isinstance(run_id, str)
        and run_id
        and document.get("persisted") is True
        and document.get("status") in {"queued", "running", "paused", "completed"}
    ):
        return run_id
    return None


def _local_now() -> datetime:
    return datetime.now().astimezone()


def desktop_deep_checkup_due(data_dir: Path, settings: UserSettings) -> datetime | None:
    schedule = deep_schedule(settings)
    if schedule.schedule == "off":
        return None
    store = ManifestCheckStateStore(data_dir / STATE_FILE_NAME)
    decision = decide(schedule, store.last_handled(), _local_now())
    return decision.scheduled_for if decision.due else None


def start_desktop_deep_checkup(
    service: AutomationService, scheduled_for: datetime
) -> dict[str, Any]:
    if not service.derived_writes_allowed():
        raise ValueError("Check now when the desktop can write to the database.")
    data_dir = service.paths.data_dir
    if desktop_deep_checkup_due(data_dir, service._settings()) != scheduled_for:
        return {}
    run = service.submit_operation_run(
        OPERATION,
        {"deep": True, "scheduled_for": scheduled_for.isoformat()},
        transport="desktop",
    )
    if (run_id := _accepted_run_id(run)) is not None:
        ManifestCheckStateStore(data_dir / STATE_FILE_NAME).record(
            last_handled=scheduled_for,
            last_outcome="started",
            last_run_id=run_id,
            last_started_at=_local_now(),
        )
    return run


def submit_scheduled_deep_checkup(
    service: AutomationService, scheduled_for: datetime
) -> str | None:
    if not service._writes_accepted_for_runs():
        return None
    runs = service.operation_runs
    if int(runs.list_runs(status="active", operation=OPERATION, limit=1).get("total") or 0):
        return None
    document = runs.submit(
        OPERATION,
        {"deep": True, "scheduled_for": scheduled_for.isoformat()},
        transport="schedule",
    )
    return _accepted_run_id(document)


class _Interrupted(Exception):
    pass


# 0.8.64: the glitch check alone's stops for the share (decode_verify_runs), and how many files
# one walk of the deep check-up names (decode_verify_runs.MAX_NAMED_PATHS is 200,000).
_SHARE_STOPS: Final = frozenset({"source_unreachable", "share_unavailable"})
_WALK_PATHS: Final = 100_000


class _ShareDropped(Exception):
    """0.8.64: a file-reading stage stopped because the network share could not be reached."""


# 0.8.64 (review T1008j/T1008k): the decode stage's stop when files of its scope were left
# unsaved (they need a scan, to be read again, or a judgement made again): not complete, and its
# files stay to do; and the reasons its item names.
_INCOMPLETE: Final = "incomplete"
_WAITING: Final = "waiting_for_full_check"
# Review T1008l: a run of the stage that paused for files to read again (decode_verify_runs).
_READ_AGAIN: Final = "read_again"
# Review T1008q: the stage completed only on an unchanged count (the Full decode check's).
_DECODE_STAGE: Final = "decode_verify"
# Review T1008p: what a file-reading stage's item adds when the Library changed since the
# check-up counted it, so it counted that stage again.
_RECOUNTED: Final = "The library changed since this check-up counted, so it counted again."
# Review T1008r (the coordinator's rulings): the check-up's self-pause when the decode stage saw
# the Library change (automation/runs.SELF_PAUSE_REASONS: Continue counts it again), how many
# such ends in a row complete the stage instead (with a plain note, ``library_kept_changing``),
# and how many of the files it then did not read its item names.
LIBRARY_CHANGED: Final = "library_changed"
_KEPT_CHANGING: Final = "library_kept_changing"
MAX_CHANGED_IN_A_ROW: Final = 3
_NOT_READ_LISTED: Final = 20
_NOT_READ_NAMED: Final = 3
# Review T1008n: the reason a saved walk of an MP3 clears, by the status its failed decode has in
# the run's ``failures`` (the decode was not completed, or the file could not be read).
_CLEARED_BY_WALK: Final[Mapping[str, str]] = {
    "not_completed": "not_completed",
    "kept_earlier_result": "not_completed",
    "unavailable": "not_read",
    "changed_during_verification": "not_read",
}


class _Incomplete(Exception):
    """0.8.64 (review T1008k): the decode stage left files unsaved (``left``: how many need a
    scan, to be read again, or a judgement made again) after saving ``saved``."""

    def __init__(self, left: Mapping[str, int], saved: int) -> None:
        super().__init__(f"{sum(left.values())} files were left unsaved.")
        self.left = dict(left)
        self.saved = saved


def _incomplete_item(key: str, name: str, stopped: _Incomplete) -> dict[str, Any]:
    """Review T1008k: the item of a decode stage that left files unsaved, saying why."""

    left = stopped.left
    scan, unread, waiting, failed, kept, elsewhere, changed = (
        left.get(part, 0)
        for part in (
            "needs_scan",
            "not_read",
            "waiting",
            "not_completed",
            "superseded",
            "elsewhere",
            "changed",
        )
    )
    parts: list[str] = []
    if changed:
        # Review T1008q: the Library changed while it ran (or files it counted are due again).
        parts.append(
            "the Library changed while it ran, or files it counted are due again: Continue counts "
            "it again"
        )
    if scan:
        it = "it" if scan == 1 else "them"
        noun = "file changed" if scan == 1 else "files changed"
        parts.append(
            f"{scan:,} {noun} since the Library last scanned {it}: scan the Library again, "
            f"and the next check-up checks {it}"
        )
    if waiting:
        noun = "file waits" if waiting == 1 else "files wait"
        parts.append(
            f"{waiting:,} {noun} to be judged again under the sensitivity chosen now (it changed "
            "while the check ran)"
        )
    if unread:
        noun = "file" if unread == 1 else "files"
        parts.append(
            f"{unread:,} {noun} could not be read as scanned (not there, changed, or gone from "
            "the Library while read)"
        )
    if kept:
        noun = "file keeps" if kept == 1 else "files keep"
        parts.append(f"{kept:,} {noun} a result another check saved while it was read")
    if failed:
        noun = "file" if failed == 1 else "files"
        parts.append(f"{failed:,} {noun} could not be checked: the decode was not completed")
    if elsewhere:
        # Review T1008o: counted for the stage, but checked by another run before it got there.
        noun, verb = ("file", "was") if elsewhere == 1 else ("files", "were")
        parts.append(
            f"{elsewhere:,} {noun} counted for it {verb} already checked by another run (or "
            "left the Library) before it reached them"
        )
    reason = (
        "library_changed"
        if changed
        else "needs_scan"
        if scan
        else _WAITING
        if waiting
        else "not_read"
        if unread
        else "superseded"
        if kept
        else "not_completed"
        if failed
        else "checked_elsewhere"
    )
    return {
        "tool": key,
        "status": "unavailable",
        "reason": reason,
        # Review T1008m: an incomplete stage is taken again by the check-up's Continue.
        "incomplete": True,
        "found": None,
        "saved": stopped.saved,
        "summary": (
            f"{name} is not complete: {'; '.join(parts)}. What it checked is kept "
            f"({stopped.saved:,} saved), and the next check-up goes on with the rest."
        ),
    }


def _count(document: Mapping[str, Any], key: str) -> int:
    value = document.get(key)
    return max(0, value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _decode_then_glitch_check(service: AutomationService) -> Callable[..., dict[str, Any]]:
    """0.8.64: the Full decode check's stage: the decode of the files without a result, then the
    glitch check alone (no decode) of the MP3 results checked before it existed. One count of
    distinct files, one limit and one progress, out of the same number, for both; a cancel or a
    stop keeps what each stored.

    An MP3 both take (the decode takes it again) is counted once, in the decode. Reviews T1008f
    and T1008g: the walk's share of the limit goes to the files only it takes; an MP3 whose
    decode this stage tried and failed is walked besides, without taking another file's turn or
    counting twice, also when the decode used the whole count; one it did not reach waits.
    Reviews T1008h and T1008i: such an MP3 is done once it is walked, never before (in the
    progress, the result and the checkpoint), so a stop before its walk leaves it to do.

    Review T1008i: the count is every file the stage can take, also an MP3 whose decode has
    findings judged under another sensitivity: the glitch check alone leaves it for a judgement
    made again, which the stage's decode run makes first (also when no file is due for a decode),
    so the stage walks it too.

    Review T1008j: a file counts once its result is saved (decode or walk), in the progress, the
    result and the checkpoint alike. Review T1008k: while files it took are left unsaved (they
    need a scan, ``needs_scan``; wait for a judgement made again, ``waiting_for_full_check``; or
    were not read, ``not_read``), the stage is not complete: what it saved counts (``saved``),
    the item says why, and the rest stays to do. Review T1008l: also a decode that was not
    completed (``not_completed``) and a file that left the Library while it was read; a run of
    the stage that paused for files to read again is no stop here (they count as unsaved).
    Review T1008m: so is a file that kept another check's result (``superseded``); a walk saved
    after a failed decode completes that file; and the check-up's Continue runs an incomplete
    stage again (its item says ``incomplete``). Review T1008n: a walk refused for another
    check's result (``not_current``, ``newer_decode``) is unsaved too (``superseded``), and a
    saved walk clears the reason of its own file only. Review T1008o: by every file's status the
    decode reported (``on_failure``), not only the failures its result lists; and the files it
    counted that it neither saved nor left unsaved for a reason (another run checked them first)
    leave it incomplete (``checked_elsewhere``): it claims only its own saves. Review T1008p:
    each file counts once across the decode and its walk, a walk clears a reason only when the
    stage saved it, and the check-up counts the stage again when the Library changed since its
    count (``run_deep_checkup``)."""

    def counted(sample: list[str] | None = None) -> int:
        decoding = service.audit_decodes(count_only=True)
        store = DecodeVerifyStore(service.session_factory)
        due = store.recheck_reasons()
        walk_only = [row[1] for row in store.stream_check_candidates() if row[0] not in due]
        if sample is not None:
            # Review T1008r: some of the files due (the decode's first, then the walks').
            listed = decoding.get("sample")
            sample.extend(str(path) for path in (listed if isinstance(listed, list) else ()))
            sample.extend(walk_only)
            del sample[_NOT_READ_LISTED:]
        return _count(decoding, "selected") + len(walk_only)

    def stage(
        *,
        count_only: bool = False,
        limit: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        if count_only:
            sample: list[str] = []
            return {"selected": counted(sample), "sample": sample}
        total = counted() if limit is None else limit
        store = DecodeVerifyStore(service.session_factory)
        due = store.recheck_reasons()
        both = {row[0] for row in store.stream_check_candidates() if row[0] in due}
        done = 0

        def say(count: int, message: str) -> None:
            if progress is not None:
                progress(min(done + count, total), total, message)

        # Review T1008p: each file of the stage once, across the decode and the walks: those
        # with a result the stage saved, and those it left without one (for any reason).
        saved_keys: set[str] = set()
        unsaved_keys: set[str] = set()
        walk_saved: set[str] = set()

        def decoded(key: str, saved: bool) -> None:
            # Review T1008i: an MP3 both take whose decode left no result is done once walked.
            # Review T1008j: any file counts once its result is saved (the progress, the result
            # and the checkpoint agree; a file without one is taken again).
            nonlocal done
            done += int(saved)
            (saved_keys if saved else unsaved_keys).add(key)

        # Review T1008o: each file the decode left without a result, with its status (all of
        # them, not only those its result lists).
        decode_failed: dict[str, str] = {}

        def failed(key: str, status: str) -> None:
            decode_failed[key] = status
            unsaved_keys.add(key)

        def walk_done(key: str, saved: bool) -> None:
            # Review T1008p: what each walk actually saved (not whether a row exists after it).
            if saved:
                saved_keys.add(key)
                walk_saved.add(key)
            else:
                unsaved_keys.add(key)

        decode = service.audit_decodes(
            limit=limit,
            is_cancelled=is_cancelled,
            progress=lambda _count, _total, message: say(0, message),
            on_file=decoded,
            on_failure=failed,
        )
        attempted = _count(decode, "processed")
        stored = _count(decode, "stored")
        # Review T1008l: a decode run that paused for files to read again left them unsaved
        # (counted below); the stage goes on and is not complete.
        stop_reason = _stop_of(decode)
        stopped = bool(decode.get("cancelled") or stop_reason)
        left = None if limit is None else max(0, limit - attempted)
        walked: dict[str, Any] = {"processed": 0, "stored": 0, "walked_again": 0}
        cancelled = bool(decode.get("cancelled"))
        # Review T1008k: the files of its scope it left unsaved, by what they need: a scan, to be
        # read again (not there, changed or scanned again meanwhile), or a judgement made again
        # (the sensitivity changed while it ran). Review T1008l: or whose decode was not
        # completed. Any keeps the stage open.
        left_unsaved: dict[str, int] = {
            "needs_scan": 0,
            "not_read": 0,
            "waiting": 0,
            "not_completed": 0,
            "superseded": 0,
        }
        _count_unsaved(left_unsaved, decode, walk=False)
        if not stopped:
            walkable = store.stream_check_candidates()
            alone = [row for row in walkable if row[0] not in both][: 0 if left == 0 else left]
            # Review T1008g: an MP3 both take whose decode this stage tried (within its count)
            # and failed is walked besides, also when the decode used the whole count.
            through = decode.get("attempted_through")
            again = [
                row
                for row in walkable
                if row[0] in both and isinstance(through, str) and row[0] <= through
            ]
            for rows, alone_now in ((alone, True), (again, False)):
                if stop_reason or cancelled:
                    break
                for start in range(0, len(rows), _WALK_PATHS):
                    part = rows[start : start + _WALK_PATHS]
                    result = service.audit_decodes(
                        mode="stream_only",
                        paths=[Path(row[1]) for row in part],
                        is_cancelled=is_cancelled,
                        progress=lambda count, _total, message: say(count, message),
                        on_file=walk_done,
                    )
                    saved_now = _count(result, "stored")
                    stored += saved_now
                    walked["stored"] += saved_now
                    walked["processed" if alone_now else "walked_again"] += _count(
                        result, "processed"
                    )
                    done += saved_now
                    # Review T1008j/T1008k: walks left unsaved keep the stage open.
                    _count_unsaved(left_unsaved, result, walk=True)
                    stop_reason = _stop_of(result)
                    cancelled = bool(result.get("cancelled"))
                    if stop_reason or cancelled:
                        break
        # Review T1008m (Low): an MP3 whose decode failed is done once its walk is saved. Review
        # T1008n (Low): the reason cleared is the one of the file whose walk was saved. Review
        # T1008p: by the walks the stage saved itself.
        _clear_walked(left_unsaved, decode_failed, walk_saved)
        if not stop_reason and not cancelled:
            # Review T1008o: the files counted for the stage that it neither saved nor left
            # unsaved for a reason: another run checked them (or they left its scope) before it
            # reached them. Not its own work: the stage is not complete, and says so. Review
            # T1008p: each file counts once, also one that failed in both the decode and its walk.
            left_unsaved["elsewhere"] = max(0, total - len(saved_keys | unsaved_keys))
        if any(left_unsaved.values()) and not stop_reason and not cancelled:
            stop_reason = _INCOMPLETE
        return {
            **decode,
            # Review T1008l: the stage never pauses itself (files left are counted as unsaved).
            "paused": False,
            "processed": done,
            "stored": stored,
            "cancelled": cancelled,
            "stop_reason": stop_reason,
            "left_unsaved": {key: value for key, value in left_unsaved.items() if value},
            "glitch_check": walked,
        }

    return stage


def _clear_walked(
    left: dict[str, int],
    decode_failed: Mapping[str, str],
    walk_saved: Iterable[str],
) -> None:
    """Review T1008m/T1008n: an MP3 walked besides its failed decode is done once its walk is
    saved: the reason of that same file (the status its decode left it with) is cleared, and no
    other file's. Review T1008o: by every file's status (``decode_failed``, as the decode
    reported it), not only those its result lists. Review T1008p: only for the walks the stage
    saved itself (``walk_saved``), not every file that has a walk now."""

    for key in walk_saved:
        status = decode_failed.get(key)
        bucket = None if status is None else _CLEARED_BY_WALK.get(status)
        if bucket is not None and left[bucket] > 0:
            left[bucket] -= 1


def _stop_of(result: Mapping[str, Any]) -> str | None:
    """Review T1008l: why a run of the stage stopped (None: it did not; a pause for files to read
    again is no stop here: they are counted as left unsaved)."""

    reason = result.get("stop_reason")
    return None if reason == _READ_AGAIN or not isinstance(reason, str) else reason


def _count_unsaved(left: dict[str, int], result: Mapping[str, Any], *, walk: bool) -> None:
    """Review T1008k: add the files ``result`` (the full decode's, or a walk's) left unsaved.
    Review T1008l: also those whose decode was not completed (with or without an earlier result)
    and those that left the Library while they were read."""

    counts = result.get("by_status")
    by_status = counts if isinstance(counts, Mapping) else {}
    reasons = result.get("unsaved")
    unsaved = reasons if isinstance(reasons, Mapping) else {}
    left["needs_scan"] += _count(unsaved, "needs_scan") + (
        _count(by_status, "changed_since_scan") if walk else 0
    )
    left["not_read"] += (
        _count(unsaved, "rescanned")
        + _count(unsaved, "left_library")
        + (
            sum(
                _count(by_status, state)
                for state in (
                    "unavailable",
                    "unreadable",
                    "changed_during_check",
                    "not_a_plain_file",
                )
            )
            if walk
            else _count(result, "unavailable") + _count(result, "changed")
        )
    )
    if not walk:
        left["not_completed"] += _count(result, "not_completed") + _count(result, "kept_earlier")
    # Review T1008m: a file that kept another check's result has no result of the stage. Review
    # T1008n: nor a walk refused for another check's result (a full check walked it first, or a
    # newer decode without a walk came first).
    left["superseded"] += sum(
        _count(unsaved, why)
        for why in ("kept_more_cautious", "newer_result", "not_current", "newer_decode")
    )
    left["waiting"] += _count(unsaved, "not_saved") + (
        _count(result, "waiting_for_full_check") if walk else 0
    )


def _read_stage(service: AutomationService, key: str) -> Callable[..., dict[str, Any]]:
    if key == "cover_facts":
        return service.read_cover_facts
    return _decode_then_glitch_check(service)


def _enabled(settings: UserSettings, key: str) -> bool:
    if key in {"plex_artists", "album_duplicates"}:
        return settings.plex_enabled
    if key == "backup_compare":
        return bool(settings.backup_compare_mirror_roots or settings.genre_restore_mirror_roots)
    return True


@dataclass(frozen=True, slots=True)
class DeepCheckPlan:
    """0.9.9: what a deep check started now would read, for the question before it."""

    # Tracks it reads whole, tracks whose covers it reads, and backup folders it compares.
    tracks: int = 0
    covers: int = 0
    backup_folders: int = 0
    plex: bool = False
    # How long reading the tracks takes at the speed of the last one (None: no run tells).
    seconds: float | None = None


def plan_deep_checkup(service: AutomationService) -> DeepCheckPlan:
    """Count what the deep check has to read, from the database alone. It reads no file and
    writes nothing."""

    settings = service._settings()
    tracks, covers = (
        _count(_read_stage(service, key)(count_only=True), "selected")
        for key in (_DECODE_STAGE, "cover_facts")
    )
    with service.session_factory() as session:
        seconds = reading_seconds(session, tracks)
    mirrors = settings.backup_compare_mirror_roots or settings.genre_restore_mirror_roots
    return DeepCheckPlan(tracks, covers, len(mirrors), bool(settings.plex_enabled), seconds)


def run_deep_checkup(
    service: AutomationService,
    settings: UserSettings,
    *,
    checks: Sequence[str] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    previous_result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the exact read-only actions; reuse completed stages and stored file results.

    Review T1008p: each file-reading stage's count is kept with the Library's generation it was
    counted at (``checkpoint`` ``generations``). When the Library changed since, the stage is
    counted again before it runs and judged on the new count; its item says so (``recounted``).

    Review T1008q (the coordinator's rulings): the Full decode check's stage is counted again
    also when Continue finds more due than the rest of its count (a file it counted is due
    again), and completes only when the generation held while it ran and nothing is due at its
    end; else it stays incomplete (``library_changed``) and Continue counts it again. Which
    stages were counted again is kept in the checkpoint (``recounted``), so the sentence
    survives another pause. A completed stage is reused within one check-up.

    Review T1008r (the coordinator's rulings): the stage is judged against the generation its
    count holds for; an end ``library_changed`` pauses the check-up (``paused``, ``stop_reason``
    :data:`LIBRARY_CHANGED`) for Continue; the :data:`MAX_CHANGED_IN_A_ROW`-th such end in a row
    completes the stage with a plain note and the files it did not read (``not_read``)."""

    if not service.derived_writes_allowed():
        raise ValueError("The deep check-up needs the inventory writer to save observations.")
    selected = tuple(dict.fromkeys(DEEP_AUDITS if checks is None else checks))
    if not selected or any(key not in DEEP_AUDITS for key in selected):
        raise ValueError("Choose a deep check-up audit listed by the operation.")
    cancelled = is_cancelled or (lambda: False)
    checkpoint = (previous_result or {}).get("checkpoint", {})
    prior_scope = checkpoint.get("scope", {})
    backup_checkpoint = (
        str(checkpoint.get("backup_checkpoint") or uuid4().hex)
        if "backup_compare" in selected
        else None
    )
    pages: dict[str, dict[str, Any]] = {
        key: dict(value) for key, value in checkpoint.get("pages", {}).items()
    }
    scope: dict[str, int] = {}
    # Review T1008m: only completed stages are reused; an incomplete one is run again.
    items: dict[str, dict[str, Any]] = {
        item["tool"]: dict(item)
        for item in (previous_result or {}).get("items", ())
        if not item.get("incomplete")
    }
    done_by_tool: dict[str, int] = {
        key: _count(checkpoint.get("done", {}), key) for key in selected
    }
    # Review T1008p: the Library's generation (its files' identities) each file-reading stage
    # was counted at, and the stages counted again because it changed since.
    generations: dict[str, int] = {
        str(key): int(value)
        for key, value in dict(checkpoint.get("generations") or {}).items()
        if isinstance(value, int) and not isinstance(value, bool)
    }
    # Review T1008q: kept in the checkpoint, so the item still says so after another pause.
    recounted: set[str] = {
        str(key) for key in checkpoint.get("recounted") or () if isinstance(key, str)
    }
    # Review T1008r: how many times in a row each stage ended because the Library changed, and
    # whether one did in this part (the check-up then pauses for Continue).
    in_a_row: dict[str, int] = {
        str(key): int(value)
        for key, value in dict(checkpoint.get("changed_in_a_row") or {}).items()
        if isinstance(value, int) and not isinstance(value, bool)
    }
    library_changed = False
    # Review T1008s: when the check-up began (its first part), so its note names only the files
    # it did not read (a file it read that became due again has a result saved since).
    started_at = str(checkpoint.get("started_at") or datetime.now(UTC).isoformat())
    produced: set[str] = set()
    continued = {key for key in selected if key in prior_scope}
    for key in selected:
        if key in prior_scope:
            scope[key] = _count(prior_scope, key)
        elif key in _FILE_READS:
            generations[key] = _library_generation(service)
            scope[key] = _count(_read_stage(service, key)(count_only=True), "selected")
        else:
            scope[key] = int(_enabled(settings, key))

    def notify(line: str) -> None:
        if progress is not None:
            progress(sum(done_by_tool.values()), sum(scope.values()), line)

    notify("Running the read-only deep check-up")
    for key in selected:
        if cancelled():
            break
        if key in items:
            continue
        name = _NAMES[key]
        if not _enabled(settings, key):
            items[key] = {
                "tool": key,
                "status": "unavailable" if key == "backup_compare" else "disabled",
                "found": None,
            }
            done_by_tool[key] = scope[key]
            continue
        if key in _FILE_READS and key in generations:
            now = _library_generation(service)
            fresh: int | None = None
            if now == generations[key] and key == _DECODE_STAGE and key in continued:
                # Review T1008q: a file it counted that is due again (a new finding about its
                # header, say) leaves more due than the rest of its count, the generation alike.
                fresh = _count(_read_stage(service, key)(count_only=True), "selected")
            if now != generations[key] or (
                fresh is not None and fresh > scope[key] - done_by_tool[key]
            ):
                # Review T1008p (the coordinator's ruling): the Library changed since this stage
                # was counted: count it again and judge it on the new count, so a file new to the
                # Library never fills the old count and a file saved again counts once.
                generations[key] = now
                scope[key] = (
                    fresh
                    if fresh is not None
                    else _count(_read_stage(service, key)(count_only=True), "selected")
                )
                done_by_tool[key] = 0
                recounted.add(key)
        carried = done_by_tool[key]
        # Review T1008r (the coordinator's ruling): the stage is judged against the generation
        # its count holds for (checked just above), so a change between that check and the
        # stage leaves it incomplete too.
        stage_generation: int | None = None
        if key == _DECODE_STAGE:
            stage_generation = generations.setdefault(key, _library_generation(service))
        kept_changing: dict[str, Any] | None = None

        def stage_progress(
            done: int,
            stage_total: int | None,
            message: str,
            *,
            key: str = key,
            carried: int = carried,
            name: str = name,
        ) -> None:
            if key in _FILE_READS:
                done_by_tool[key] = min(scope[key], carried + done)
            elif key == "backup_compare" and stage_total:
                scope[key] = stage_total
                done_by_tool[key] = min(stage_total, done)
            detail = f" · {done:,} of {stage_total:,}" if stage_total else ""
            title = message if key == "backup_compare" else name
            notify(f"{title}{detail}")

        try:
            if key in _FILE_READS:
                remaining = scope[key] - carried
                outcome = (
                    _read_stage(service, key)(
                        limit=remaining, is_cancelled=cancelled, progress=stage_progress
                    )
                    if remaining
                    else {}
                )
                if cancelled() or outcome.get("cancelled") or outcome.get("stopped"):
                    done_by_tool[key] = min(scope[key], carried + _count(outcome, "stored"))
                    break
                stop = outcome.get("stop_reason")
                if stage_generation is not None and stop in {None, _INCOMPLETE}:
                    # Review T1008q (the coordinator's ruling): complete only when the Library's
                    # generation held while it ran and nothing it counted is due again; else it
                    # stays incomplete, and Continue counts it again. Review T1008r: the check-up
                    # pauses for that Continue, and the third such end in a row completes the
                    # stage with a plain note instead (which files it did not read). Review
                    # T1008s: the generation is compared first, also for a stage left
                    # incomplete (a Library that shrank while it ran pauses it too).
                    due = _read_stage(service, key)(count_only=True)
                    due_now = _count(due, "selected")
                    if (stop is None and due_now) or (
                        _library_generation(service) != stage_generation
                    ):
                        done_by_tool[key] = min(scope[key], carried + _count(outcome, "processed"))
                        streak = in_a_row.get(key, 0) + 1
                        if streak < MAX_CHANGED_IN_A_ROW:
                            in_a_row[key] = streak
                            raise _Incomplete(
                                {"changed": max(1, due_now)}, _count(outcome, "stored")
                            )
                        not_read = _not_read(service, started_at)
                        kept_changing = {
                            "reason": _KEPT_CHANGING,
                            "not_read": not_read[:_NOT_READ_LISTED],
                            "not_read_count": len(not_read),
                        }
                        stop = None  # review T1008r: it completes, with the note
                    in_a_row.pop(key, None)
                if stop == _INCOMPLETE:
                    # Review T1008j/T1008k: not complete: what it saved counts, the rest stays.
                    done_by_tool[key] = min(scope[key], carried + _count(outcome, "processed"))
                    left = outcome.get("left_unsaved")
                    raise _Incomplete(
                        left if isinstance(left, Mapping) else {}, _count(outcome, "stored")
                    )
                if stop in _SHARE_STOPS:
                    # 0.8.64: the network share dropped; what the check stored is kept, and the
                    # count stays at the files it went through.
                    done_by_tool[key] = min(scope[key], carried + _count(outcome, "processed"))
                    raise _ShareDropped(str(stop))
                if stop:
                    raise ValueError("The underlying check could not finish.")
                # Bounds and interpretation come from the same saved-facts code as the hub.
                result = run_checkup(
                    service.session_factory,
                    checks=[key],
                    settings=settings,
                    may_save=service.derived_writes_allowed,
                )
                item = result["items"][0]
                if outcome.get("decoder_available") is False:
                    item = {"tool": key, "found": None, "status": "unavailable"}
                if kept_changing is not None:
                    said = str(item.get("summary") or "").strip()
                    note = _kept_changing_note(
                        int(kept_changing.pop("not_read_count")), kept_changing["not_read"]
                    )
                    item = {**item, **kept_changing, "summary": f"{said} {note}".strip()}
            else:
                # A tool run in another window may finish while this audit counts.
                # Snapshot just this tool and compare its save revision under the writer lock.
                with service.session_factory() as session:
                    expected = ToolAuditRepository(session).load_all().get(key)
                audit_started = datetime.now(UTC)
                counts = (
                    _run_written_files_audit(service, key, cancelled, stage_progress, pages)
                    if key in WRITTEN_FILES_TOOLS
                    else _run_explicit_audit(
                        service, key, cancelled, stage_progress, backup_checkpoint=backup_checkpoint
                    )
                )
                if cancelled():
                    break
                with service.session_factory.begin() as session:
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                    if service.derived_writes_allowed():
                        repository = ToolAuditRepository(session)
                        if repository.load_all().get(key) == expected:
                            repository.save(key, counts.record(audit_started))
                item = {
                    "tool": key,
                    "status": "current",
                    "found": counts.found,
                    "unread": counts.unread,
                    "unsolved": counts.unsolved,
                    "summary": counts.summary,
                    "checked_at": audit_started.isoformat(),
                }
        except _Interrupted:
            break
        except _Incomplete as stopped:
            if stopped.left.get("changed"):
                library_changed = True  # review T1008r: the check-up pauses for Continue
            else:
                in_a_row.pop(key, None)  # review T1008r: another end breaks the run of them
            items[key] = _incomplete_item(key, name, stopped)
            produced.add(key)
            notify(f"{name} is not complete")
            continue
        except _ShareDropped as dropped:
            in_a_row.pop(key, None)
            why = (
                "8 files in a row could not be read"
                if str(dropped) == "share_unavailable"
                else "the network share could not be reached"
            )
            items[key] = {
                "tool": key,
                "status": "unavailable",
                "incomplete": True,
                "found": None,
                "summary": (
                    f"{name} stopped: {why}. What it checked is kept, and the next check-up goes "
                    "on with the rest."
                ),
            }
            notify(f"{name} stopped")
            continue
        except (OSError, RuntimeError, ValueError):
            if cancelled():
                break
            in_a_row.pop(key, None)
            item = {
                "tool": key,
                "status": "unavailable",
                "found": None,
                "summary": f"{name} could not finish. Open the tool to check its setup.",
            }
        items[key] = item
        produced.add(key)
        done_by_tool[key] = scope[key]
        notify(f"{name} finished")
    for key in recounted & produced:
        # Review T1008p: the item says the stage was counted again.
        said = str(items[key].get("summary") or "").strip()
        items[key] = {
            **items[key],
            "recounted": True,
            "summary": f"{said} {_RECOUNTED}".strip(),
        }
    cancelled_now = len(items) != len(selected)
    # Review T1008r (the coordinator's ruling): a stage that saw the Library change pauses the
    # check-up (the operation runner's self-pause), so its Continue counts that stage again.
    paused = library_changed and not cancelled_now
    return {
        "items": list(items.values()),
        "count": len(items),
        "total": len(selected),
        "cancelled": cancelled_now,
        **({"paused": True, "stop_reason": LIBRARY_CHANGED} if paused else {}),
        "checkpoint": {
            "scope": scope,
            "done": done_by_tool,
            "pages": pages,
            "backup_checkpoint": backup_checkpoint,
            "generations": generations,
            "recounted": sorted(recounted),
            "changed_in_a_row": dict(sorted(in_a_row.items())),
            "started_at": started_at,
        },
    }


def _not_read(service: AutomationService, since: str) -> list[str]:
    """Review T1008s: the files the decode stage has due now that this check-up did not read, in
    the count's order: every file due (the decode's and the walks') except those whose saved
    result is from this check-up (saved at or after ``since``: read, then due again).

    0.8.65: an MP3 the glitch check alone read counts as read too: its walk keeps the decode's
    time and records its own (``StoredVerification.read_since``); it was named as not read."""

    from beatneat.automation.decode_verify_runs import DecodeVerifyRuns

    store = DecodeVerifyStore(service.session_factory)
    due = store.recheck_reasons()
    paths = DecodeVerifyRuns(service).due_paths() + [
        row[1] for row in store.stream_check_candidates() if row[0] not in due
    ]
    by_key = {verification_key(path): path for path in paths}
    stored = store.get_many(by_key)
    return [
        path
        for key, path in by_key.items()
        if key not in stored or not stored[key].read_since(since)
    ]


def _kept_changing_note(count: int, not_read: Sequence[str]) -> str:
    """Review T1008r: what a decode stage completed after the Library changed
    :data:`MAX_CHANGED_IN_A_ROW` times in a row says: that, and the files it did not read."""

    said = "The library kept changing while this check-up ran, so it stopped counting again"
    if not count:
        return f"{said}; it read every file it counted."
    named = ", ".join(not_read[:_NOT_READ_NAMED])
    if count > len(not_read[:_NOT_READ_NAMED]):
        named += ", and others"
    noun, them = ("file wasn't", "it") if count == 1 else ("files weren't", "them")
    return f"{said}: {count:,} {noun} read ({named}). The next check-up reads {them}."


def _library_generation(service: AutomationService) -> int:
    """Review T1008p: the Library's generation: it moves whenever a file joins or leaves the
    Library or its identity (path, size, modification time, availability) changes."""

    with service.session_factory() as session:
        return CheckupRepository(session).file_clock().generation


def _run_written_files_audit(
    service: AutomationService,
    key: str,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int | None, str], None],
    pages: dict[str, dict[str, Any]],
) -> PageCounts:
    """The files BeatNeat wrote, in the one call that the tool's page makes. A stop keeps what was
    counted; Continue goes on there while the files are the same ones."""

    audit = {
        "release_ids": service.audit_release_ids,
        "credits": service.audit_credits,
        "comment_frames": service.audit_comment_frames,
    }[key]
    with service.session_factory() as session:
        observed = CheckupRepository(session).file_clock().generation
    before = pages.pop(key, {})
    if before.get("generation") != observed or not isinstance(before.get("unread"), int):
        # A scan or a write can change what the files hold. An older part has no such numbers.
        before = {}
    known = PageCounts(
        _count(before, "found"), "", _count(before, "unread"), _count(before, "unsolved")
    )
    offset = _count(before, "offset")
    result = audit(
        limit=1,
        offset=offset,
        whole=True,
        known_scope=before.get("scope_id") if offset else None,
        is_cancelled=cancelled,
        progress=lambda done, total, _said: progress(done, total, _NAMES[key]),
    )
    counts = written_files_counts(key, result)
    if offset and _count(result, "offset") == offset:
        counts = known.plus(counts)
        counts = replace(counts, headline=written_files_headline(counts.found, offset))
    if result.get("cancelled"):
        pages[key] = {
            "generation": observed,
            "offset": _count(result, "offset") + _count(result, "scanned"),
            "found": counts.found,
            "unread": counts.unread,
            "unsolved": counts.unsolved,
            "scope_id": result.get("scope_id"),
        }
        raise _Interrupted
    return counts


def _listed(
    read: Callable[..., Mapping[str, Any]], *, page: int, **scope: Any
) -> Iterator[Mapping[str, Any]]:
    """Every page of a list. Only the first call reads Plex anew."""

    offset: int | None = 0
    while offset is not None:
        result = read(limit=page, offset=offset, **scope)
        yield result
        following = result.get("next_offset")
        offset = following if isinstance(following, int) and following > offset else None
        scope["refresh"] = False


def _run_explicit_audit(
    service: AutomationService,
    key: str,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int | None, str], None],
    *,
    backup_checkpoint: str | None,
) -> PageCounts:
    def guarded(done: int, total: int | None, message: str) -> None:
        if cancelled():
            raise _Interrupted
        progress(done, total, message)

    match key:
        case "backup_compare":
            return _backup_compare(service, cancelled, progress, backup_checkpoint)
        case "artist_names":
            pages = list(
                _listed(
                    service.audit_artist_names,
                    page=_NAMES_PAGE,
                    refresh=True,
                    is_cancelled=cancelled,
                    progress=guarded,
                )
            )
            return artist_names_counts(
                (item for page in pages for item in page["items"]), pages[0]["sources"]
            )
        case "content_mismatch":
            result = service.content_mismatch_audit(
                limit=1, is_cancelled=cancelled, progress=guarded
            )
            return content_mismatch_counts(result)
        case "folder_art":
            return _folder_art(service, cancelled, guarded)
        case "plex_artists":
            return _plex_artists(service, cancelled, guarded)
        case "album_duplicates":
            pages = list(
                _listed(
                    service.audit_plex_album_duplicates,
                    page=_ALBUM_PAGE,
                    refresh=True,
                    is_cancelled=cancelled,
                    progress=guarded,
                )
            )
            return album_duplicate_counts(
                (item for page in pages for item in page["items"]),
                albums=_count(pages[-1], "albums_total"),
                without_artist=_count(pages[-1], "albums_without_artist"),
            )
        case _:
            raise ValueError("Unknown deep check-up audit.")


def _folder_art(
    service: AutomationService,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int | None, str], None],
) -> PageCounts:
    """The folders with an image and those whose image was moved away last, by the page's one rule
    (``folder_finding``). A folder of one album is right only when its covers were compared too."""

    settings = service._settings()
    try:
        result = service.audit_folder_art(limit=_ART_FOLDERS, progress=progress)
    except NoLibraryRootError as error:
        if not error.away:
            raise  # nothing was checked: the last result stays
        return folder_art_counts({}, unread=len(error.away))
    items = result["items"]
    journal = FolderArtJournal(service.session_factory)
    batch = journal.latest_restorable_batch()
    auditor = FolderArtAuditService(service.session_factory, intake_folders=settings.intake_folders)
    listed = {item["folder"] for item in items}
    moved = {item.folder for item in journal.operations(batch)} if batch is not None else set()
    for folder in moved:
        inside = any(folder.is_relative_to(root) for root in result["scope"])
        if inside and str(folder) not in listed:
            listing = auditor.list_folder(folder)
            if listing.error is None and listing.audio_files:
                items.append(auditor.analyze(listing).document())
    findings: Counter[str] = Counter(folder_finding(item) for item in items)
    compare = [Path(item["folder"]) for item in items if folder_finding(item) == "compare"]
    covers = FolderCovers(service.session_factory, settings)

    def answer(folder: Path) -> str:
        return "" if cancelled() else covers.answer(folder)

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="folder-art-check") as pool:
        for done, found in enumerate(pool.map(answer, compare), start=1):
            progress(done, len(compare), _NAMES["folder_art"])
            findings[found] += 1
    not_listed = _count(result, "total") - _count(result, "count")
    return folder_art_counts(
        findings,
        unread=not_listed + _count(result, "error_count") + _count(result, "folders_not_scanned"),
    )


def _backup_compare(
    service: AutomationService,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int | None, str], None],
    backup_checkpoint: str | None,
) -> PageCounts:
    result = service.backup_compare_audit(
        limit=_BACKUP_PAGE,
        checkpoint_namespace=backup_checkpoint,
        is_cancelled=cancelled,
        progress=progress,
    )
    if result.get("stopped"):
        progress(
            _count(result, "next_offset"),
            _count(result, "listed"),
            "Comparing with the backup copies",
        )
        raise _Interrupted
    if any(mirror.get("skipped") for mirror in result["mirrors"]):
        raise ValueError("A configured backup mirror could not be reached.")
    rows = list(result["rows"])
    report_id, total = result.get("report_id"), _count(result, "rows_total")
    while report_id and len(rows) < total:
        more = service.backup_compare_audit(
            report_id=str(report_id), limit=_BACKUP_PAGE, offset=len(rows)
        )["rows"]
        if not more:
            break
        rows.extend(more)
    return backup_compare_counts(result, sum(bool(row.get("restore_operation_id")) for row in rows))


def _plex_artists(
    service: AutomationService,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int | None, str], None],
) -> PageCounts:
    """The three lists that the page reads: what disagrees, what only sorts wrong, and how many
    of the others have tracks that could not be compared."""

    def read(refresh: bool, **scope: Any) -> list[Mapping[str, Any]]:
        return list(
            _listed(
                service.audit_plex_artists,
                page=_PLEX_PAGE,
                refresh=refresh,
                is_cancelled=cancelled,
                progress=progress,
                **scope,
            )
        )

    wrong = read(True, classes=[name for name in PLEX_ARTIST_CLASSES if name != "ok"])
    sorts = service.audit_plex_artists(
        classes=["ok"], repairable_only=True, limit=1, is_cancelled=cancelled, progress=progress
    )
    right = service.audit_plex_artists(
        classes=["ok"], limit=1, is_cancelled=cancelled, progress=progress
    )
    return plex_artist_counts(
        (item for page in wrong for item in page["items"]),
        sorted_wrong=_count(sorts, "total"),
        partly=max(0, _count(right, "partly_known_count") - _count(sorts, "partly_known_count")),
        total=_count(right["summary"], "items"),
    )
