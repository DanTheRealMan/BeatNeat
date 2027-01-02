"""Run an Inbox check under the writer lease. The service owns transport registration.

The arrival table is the index. Small, separate checkpoint documents hold the order,
receipt IDs and retry clocks it cannot express. A checkpoint is never write authority:

* A plan counts only under the permission and the rules it was made with (``Track.grant_id``,
  ``Track.rules``). When one of them changes before the song is written, the song is planned again.
* A step that a stop cut off (``Track.pending``) is settled from its journal (:func:`_settle`), so
  a song is written once and goes on. Only when the journal can't tell does it wait for a person.
"""

from __future__ import annotations

import json
import os
import shutil
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from importlib import import_module
from itertools import batched
from pathlib import Path
from threading import Lock
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4
from weakref import WeakKeyDictionary

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from beatneat.application.companion_files import path_present
from beatneat.application.full_screen import app_fills_screen
from beatneat.application.inbox_arrivals import Arrivals, arrivals
from beatneat.application.inbox_rules import (
    InboxRules,
    PermissionRefusedError,
    holds,
    inner_folders,
    missing_choice,
    rules_now,
    running,
)
from beatneat.application.inbox_write import InboxPreview, InboxSong, plan_inbox_writes
from beatneat.application.metadata_mutation import MetadataMutationExecutor, capture_source_identity
from beatneat.application.move_folders import emptied, is_away, out_of_reach
from beatneat.application.recovery_availability import recovery_run
from beatneat.automation.overnight_measure_operations import may_write
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.inbox_repository import MOST_ROWS, InboxRepository, written_operations
from beatneat.db.intake_repository import IntakeRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel
from beatneat.domain.inbox import (
    ArrivalState,
    ArrivedSong,
    InboxChoices,
    InboxFolder,
    InboxGrant,
)
from beatneat.domain.inbox import Step as StepName
from beatneat.domain.inbox import inbox_key as _key
from beatneat.filesystem.file_identity import path_facts
from beatneat.logging import diagnostic_event
from beatneat.ui import messages_inbox_run as words

if TYPE_CHECKING:
    from beatneat.application.duplicate_copies import AuditSettings, CopyRow
    from beatneat.application.inbox_copies import CopyDecision
    from beatneat.automation.service import AutomationService
    from beatneat.domain.duplicate_albums import AlbumTrack
    from beatneat.domain.duplicate_copies import CopyFacts

type Doc = dict[str, Any]
type Checkpoint = Callable[[int, int, str], None]
_INTERVALS = {
    "every_15_minutes": 15,
    "every_30_minutes": 30,
    "hourly": 60,
    "every_2_hours": 120,
    "every_6_hours": 360,
    "every_12_hours": 720,
}
_LOCK = Lock()
_BUSY: set[Path] = set()
# Current check only. Historical step totals include unrelated, already filed songs.
_LIVE: dict[Path, Doc] = {}


def live_progress() -> Doc:
    """One atomic snapshot for the desktop strip. No database or file reads."""
    # Writers replace snapshots. Never wait for a recovery holding the writer lock.
    active = _LIVE.copy().values()
    return (
        {
            key: sum(row.get(key, 0) for row in active)
            for key in ("filed", "total", "waits", "removed")
        }
        if active
        else {}
    )


def _meter(path: Path, total: int, checkpoint: Checkpoint | None) -> Checkpoint:
    started = monotonic()
    last = 0

    def report(done: int, _size: int, step: str) -> None:
        nonlocal last
        last = max(last, min(done, total))
        seconds = round((monotonic() - started) * (total - last) / last) if last else None
        with _LOCK:
            _LIVE[path] = {
                **_LIVE.get(path, {}),
                "done": last,
                "total": total,
                "seconds_left": seconds,
            }
        if checkpoint:
            checkpoint(last, total, step)

    return report


_STARTS: WeakKeyDictionary[AutomationService, set[Path]] = WeakKeyDictionary()
# These wait for something else than an answer, so each check looks again.
_RETRY = {
    "source_retry",
    "playlist_retry",
    "album_wait",
    "interrupted",
    "write_interrupted",
    "copy_recovery",
}
# These wait for the permission. They are planned again under the one that is given.
_NOT_ALLOWED = {"prepared", "permission", "offline", "daily_limit", "unknown", "away"}
_ASKS_REVIEW = {"review", "album", "cover"}
# Another choice of the folder can answer these too.
_CHOICES = {"destination", "playlist_program", "playlist_folder"}
_BY_RULES = _ASKS_REVIEW | _CHOICES | {"copy", "playlist", "large"}
_STOPPED = {"person", "failures"}
_INCOMPLETE = {"busy", "failed", "away", "screen", "person", "failures", "space", "again"}
# These stops end by themselves. The next look goes on at once, without waiting for its time.
_GOES_ON = {"screen", "person", "again"}
# What the comparison needs of a song.
_SONG = (
    "id",
    "path",
    "normalized_path",
    "size_bytes",
    "modified_time_ns",
    "title",
    "artist",
    "album",
    "album_artist",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "duration_seconds",
    "bitrate",
    "sample_rate",
    "channels",
    "audio_integrity_state",
    "review_state",
    "current_fingerprint_id",
    "fingerprint_state",
)
# Saved with one transaction, so that nobody waits long for the database.
_AT_ONCE = 100
# A real album is never cut in two. Above this many songs it is no album.
_LARGEST = 1_000


def next_check(choices: InboxChoices, now: datetime) -> datetime | None:
    if choices.check_schedule == "daily":
        hour, minute = map(int, choices.check_time.split(":"))
        local = now.astimezone()
        target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= local:
            target += timedelta(days=1)
        return target.astimezone(now.tzinfo)
    interval = _INTERVALS.get(choices.check_schedule)
    return now + timedelta(minutes=interval) if interval else None


def batches[T](groups: Iterable[Sequence[T]], limit: int) -> Iterator[list[T]]:
    """Never turn an album into the tail of one run and the head of another."""
    pending: list[T] = []
    for group in groups:
        if pending and len(pending) + len(group) > limit:
            yield pending
            pending = []
        pending.extend(group)
    if pending:
        yield pending


def _load(session: Session, key: str) -> Doc:
    row = session.get(AppSettingModel, key)
    return json.loads(row.value) if row else {}


def _save(session: Session, key: str, data: Doc) -> None:
    row = session.get(AppSettingModel, key)
    if row is None:
        row = AppSettingModel(key=key)
        session.add(row)
    row.value = json.dumps(data)
    row.updated_at = datetime.now(UTC)


def _clock(service: AutomationService, folder: Path, **updates: Any) -> Doc:
    key = _key("clock", folder)
    with service.session_factory.begin() as session:
        state = _load(session, key)
        if updates:
            state.update(updates)
            _save(session, key, state)
        return state


def pause(service: AutomationService, folder: Path) -> None:
    _clock(service, folder, paused=True, reason="person")


def resume(service: AutomationService, folder: Path) -> None:
    _clock(service, folder, paused=False, reason="", again=True)


def _open(session: Session, folder: Path, *states: ArrivalState) -> list[ArrivedSong]:
    """The songs on their way. Those that are done can be many thousands, and nobody asks them."""

    found: list[ArrivedSong] = []
    for state in states or ("arriving", "working", "waits"):
        offset = 0
        while True:
            rows, total = InboxRepository(session).page(
                folder, state, limit=MOST_ROWS, offset=offset
            )
            found.extend(rows)
            offset += len(rows)
            if offset >= total or not rows:
                break
    return found


def _documents(session: Session, keys: Sequence[str]) -> dict[str, Doc]:
    found: dict[str, Doc] = {}
    for part in batched(keys, 500):
        rows = session.execute(
            select(AppSettingModel.key, AppSettingModel.value).where(AppSettingModel.key.in_(part))
        )
        found.update((key, json.loads(value)) for key, value in rows)
    return found


@dataclass
class Track:
    original: str
    run_id: str
    order: list[str]
    current: str
    digest: str = ""
    done: dict[str, Doc] = field(default_factory=dict)
    pending: str = ""
    reason: str = ""
    step: str = "landed"
    state: ArrivalState = "working"
    grant_id: int | None = None
    waits: dict[str, str] = field(default_factory=dict)
    candidate_id: str | None = None
    fields: dict[str, list[str]] = field(default_factory=dict)
    locks: list[str] = field(default_factory=list)
    gain: Doc = field(default_factory=dict)
    # The plan's word for a song that is right as it is. Its proposal is closed without a write.
    settled: str = ""
    programmes: dict[str, str] = field(default_factory=dict)
    shared_playlist: bool = False
    # The file as BeatNeat left it, and its line in the list of arrivals.
    size: int = 0
    modified: int = 0
    line: int = 0
    # The rules that the plan was made under (``inbox_rules.rules_now``).
    rules: str = ""
    # What the journal calls the step that is under way.
    intent: str = ""
    # The receipts of a step that a stop cut off after a part of it, and what it had begun.
    kept: Doc = field(default_factory=dict)
    # What Review said about the song when it was planned.
    answer: str = ""
    copy_choice: Doc = field(default_factory=dict)
    # Display facts only. A suggested recording and a comparison are never write authority.
    tags_read: Doc = field(default_factory=dict)
    question: str = ""
    compare_path: str = ""
    compare_paths: list[str] = field(default_factory=list)
    whole_delivery: bool = False
    library_album: str = ""
    album_limits: dict[str, str] = field(default_factory=dict)
    copy_answer: Doc = field(default_factory=dict)
    # The journal operations that Undo took back: Activity still knows whose they were.
    taken_back: list[str] = field(default_factory=list)
    # Where the finished steps were made, when its music folder moved afterwards. Undo belongs to
    # those places (``application/moved_folder_values``).
    made_at: dict[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, saved: Doc) -> Track | None:
        """None: another version saved more than this one knows."""

        if not saved or saved.keys() - {item.name for item in fields(cls)}:
            return None
        return cls(**saved)

    def seen(self, identity: Any) -> None:
        self.digest = identity.sha256_hex
        self.size = identity.size_bytes
        self.modified = identity.modified_time_ns

    def changed_files(self) -> bool:
        """Whether BeatNeat wrote or moved the file, so that a new plan can't start from zero."""

        return bool(self.pending or self.kept or any(self.done.values()))

    def plan_again(self) -> None:
        for name in ("name", "compare", "measure"):
            self.done.pop(name, None)
        self.copy_choice = {}
        self.question = self.compare_path = ""
        self.compare_paths = []
        self.candidate_id = None
        self.fields = {}
        self.locks = []
        self.gain = {}

    def additions(self) -> list[str]:
        return list(
            dict.fromkeys(
                [*self.programmes.values(), *self.done.get("playlist", {}).get("additions", [])]
            )
        )

    @property
    def path(self) -> Path:
        return Path(self.current)

    @property
    def key(self) -> str:
        return _key("song", self.original, self.run_id)

    def retry(self, reason: str, now: datetime, interval: timedelta) -> bool:
        since = self.waits.setdefault(reason, now.isoformat())
        return now < datetime.fromisoformat(since) + interval


class Wait(Exception):
    def __init__(self, reason: str, *, album: str = "") -> None:
        self.reason = reason
        self.album = album


class Stop(Wait):
    pass


def _skip(context: Context) -> None:
    return None


def _refuse(context: Context, plan: Any) -> Doc:
    raise Wait("failed")


def _unsettled(context: Context) -> bool:
    return False


def _unchecked(context: Context, receipt: Doc) -> bool:
    return False


def _no_undo(service: AutomationService, receipt: Doc) -> bool:
    return False


@dataclass(frozen=True)
class Step:
    name: str
    prepare: Callable[[Context], Any] = _skip
    apply: Callable[[Context, Any], Doc] = _refuse
    read_back: Callable[[Context, Doc], bool] = _unchecked
    undo: Callable[[AutomationService, Doc], bool] = _no_undo
    # Ask the journal what became of this step after a stop. False: it can't tell.
    settle: Callable[[Context], bool] = _unsettled
    # False: it changes no song, so a song that the person changed meanwhile is no reason to wait.
    songs: bool = True


@dataclass
class Context:
    service: AutomationService
    folder: InboxFolder
    grant: InboxGrant | None
    permit: WriterPermit
    now: datetime
    tracks: list[Track]
    checkpoint: Checkpoint | None = None
    progress: int = 0
    total: int = 0
    changed: dict[Path, int] = field(default_factory=dict)
    recordings: dict[int, str] = field(default_factory=dict)
    albums: dict[Path, tuple[int, int]] = field(default_factory=dict)
    # The songs of whole albums, here and in the library, and the sounds of each of these albums.
    whole: dict[str, frozenset[int | None]] = field(default_factory=dict)
    members: dict[str, tuple[AlbumTrack, ...]] = field(default_factory=dict)
    rules: str = ""
    # Only the desktop can approve these particular arrivals above the daily limit.
    confirmed: dict[tuple[str, int, str], str] = field(default_factory=dict)
    reported: dict[int, str] = field(default_factory=dict)

    @property
    def choices(self) -> InboxChoices:
        return self.folder.choices

    @property
    def song(self) -> Track:
        return self.tracks[0]

    @property
    def paths(self) -> list[Path]:
        return [song.path for song in self.tracks]

    def guard(self, session: Session) -> None:
        if not self.permit.holds_in(session):
            raise Stop("not_writer")
        if rules_now(self.folder.path, session) != self.rules:
            # A choice or a setting was changed. The songs that aren't written yet are planned
            # again at once, under the permission as it is then.
            raise Stop("again")
        if not self.grant or not holds(self.grant, session):
            raise Stop("permission")
        if self.confirmed:
            if any((t.run_id, t.line, t.original) not in self.confirmed for t in self.tracks):
                raise Stop("daily_limit")
        elif _too_many(session, self.folder):
            raise Stop("daily_limit")

    def halted(self) -> str:
        """Why the long reading before the first write has to end now, or nothing."""

        if self.choices.pause_full_screen and app_fills_screen():
            return "screen"
        if _clock(self.service, self.folder.path).get("paused"):
            return "person"
        return "" if self.permit() else "not_writer"

    def ended(self) -> Callable[[], bool]:
        """:meth:`halted` for a loop that asks it for each song: once a second is enough."""

        asked, answer = monotonic(), False

        def ask() -> bool:
            nonlocal asked, answer
            if not answer and monotonic() - asked >= 1:
                asked, answer = monotonic(), bool(self.halted())
            return answer

        return ask

    def check(self, *, songs: bool = True) -> None:
        with self.service.session_factory.begin() as session:
            self.guard(session)
        if songs:
            self.check_files()

    def check_files(self) -> None:
        try:
            backup = self.service._backup_root()
            needed = sum(p.stat().st_size for p in self.paths)
            if shutil.disk_usage(backup).free < needed:
                raise Stop("space")
            self.service._require_recovery_capacity(
                self.service._recovery_capacity(
                    backup, planned_file_count=len(self.tracks), planned_bytes=needed, reserve=False
                )
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise Stop("space") from exc
        for song in self.tracks:
            if song.copy_choice.get("answered") and "file" not in song.done:
                _decision(replace(self, tracks=[song]))
            if not song.digest or capture_source_identity(song.path).sha256_hex != song.digest:
                raise Wait("changed")

    def save(self, *, intent: bool = False, answering: bool = False) -> None:
        for part in batched(self.tracks, _AT_ONCE):
            with self.service.session_factory.begin() as session:
                if intent:
                    self.guard(session)
                elif not self.permit.holds_in(session):
                    raise Stop("not_writer")
                repo = InboxRepository(session)
                for track in part:
                    if answering:
                        saved = session.get(AppSettingModel, track.key)
                        waiting = repo.copy_question(track.line)
                        if (
                            not waiting
                            or waiting.path != track.path
                            or waiting.run_id != track.run_id
                            or not saved
                            or saved.updated_at.isoformat() != track.copy_answer["version"]
                        ):
                            raise Stop("changed")
                    _save(session, track.key, asdict(track))
                    repo.move_on(
                        # With its present size and time: BeatNeat may have changed the file.
                        ArrivedSong(
                            Path(track.original),
                            self.folder.path,
                            track.size,
                            track.modified,
                            id=track.line,
                        ),
                        cast(StepName, track.step),
                        track.state,
                        track.reason,
                        track.run_id,
                        library_path=track.path if track.state == "filed" else None,
                    )
        if not intent and self.checkpoint:
            # Count transitions only after commit. replace(context, tracks=...) shares the
            # batch's previous states, and the folder meter spans consecutive batches.
            changes: Counter[str] = Counter()
            for track in self.tracks:
                previous = self.reported.get(track.line, "")
                # A verified move is visible while server and playlist work continues.
                # A later wait takes this song out of the filing count again.
                moved = (
                    track.state == "working"
                    and track.done.get("file")
                    and track.path != Path(track.original)
                )
                state = "filed" if moved else track.state
                if previous != state:
                    changes[previous] -= 1
                    changes[state] += 1
                    self.reported[track.line] = state
            if changes:
                with _LOCK:
                    meter = _LIVE.get(self.folder.path, {})
                    _LIVE[self.folder.path] = {
                        **meter,
                        "filed": meter.get("filed", 0) + changes["filed"],
                        "waits": meter.get("waits", 0) + changes["waits"],
                        "removed": meter.get("removed", 0) + changes["removed_as_copy"],
                    }
            self.checkpoint(self.progress, self.total, self.song.step)

    def wait(self, reason: str) -> None:
        for track in self.tracks:
            track.state = "waits"
            track.reason = reason
        self.save()

    def perform(self, step: Step) -> None:
        if any(song.pending for song in self.tracks):
            raise Wait("interrupted")
        if not self.permit():
            raise Stop("not_writer")
        receipt: Doc = {}
        plan = step.prepare(self)
        if plan is not None:
            self.check(songs=step.songs)
            for track in self.tracks:
                track.pending = step.name
            self.save(intent=True)
            try:
                with running(self.grant) if self.grant else nullcontext():
                    receipt = step.apply(self, plan)
            except (PermissionRefusedError, RuntimeError, ValueError) as error:
                if not _refused(error):
                    raise
                # The journal asked in the transaction of the write and wrote nothing.
                _settled(self, step)
                self.save()
                self.check(songs=False)  # says what changed meanwhile
                raise Stop("permission") from error
            if not step.read_back(self, receipt):
                raise Wait("interrupted")
        writes = step.undo is not _no_undo
        for track in self.tracks:
            track.pending = track.intent = ""
            track.done[step.name] = receipt
            if writes:  # What a stop left half done never belongs to a step that only reads.
                if step.songs:
                    track.done[step.name] = {**track.kept, **receipt}
                track.kept = {}
            track.state = "filed" if step.name == "playlist" else "working"
            if step.name == "file" and receipt.get("copy") == "leave":
                track.state = "removed_as_copy"
            track.step = step.name
            if step.name == "playlist" and track.reason:
                track.state = "waits"
                track.done.pop(step.name)
            if step.name == "name" and track.reason:
                track.state = "waits"
                track.done.pop("name", None)
        self.save()


def _remember(service: AutomationService, paths: list[Path]) -> None:
    with service.session_factory.begin() as session:
        IntakeRepository(session).remember(
            (path, info.st_size, info.st_mtime_ns) for path in paths if (info := path.stat())
        )


def _cut_off(context: Context) -> Stop:
    """BeatNeat is closing, or one of the reasons of ``halted``. A person's Pause is only that."""

    return Stop(context.halted() or "again")


def _file_tags(path: Path) -> Doc:
    """Take the label from the file on the worker, before looking for candidates."""
    from beatneat.audio.tag_editor import read_form_tags

    try:
        tags = read_form_tags(path)
    except (OSError, RuntimeError, ValueError):
        return {}  # unreadable is not the same as untagged
    return {
        "untagged": not any(tags.values()),
        **{
            key: " / ".join(tags.get(key, ()))
            for key in ("title", "artist", "album", "album_artist")
        },
    }


def _read(context: Context) -> None:
    paths = context.paths
    _remember(context.service, paths)
    context.service.scan(selected_files=paths)
    for track in context.tracks:
        track.tags_read = _file_tags(track.path)
    if context.service.process_library(paths, is_cancelled=context.ended()).get("cancelled"):
        raise _cut_off(context)


def _known(service: AutomationService, paths: Iterable[Path]) -> dict[str, tuple[int, str]]:
    """Total of tracks and album of each song, as it was read. One that couldn't be read is left
    out, so it holds no other song."""

    from beatneat.db.models import InventoryRecordModel as Record

    found: dict[str, tuple[int, str]] = {}
    with service.session_factory() as session:
        for part in batched((normalize_path(path) for path in paths), 500):
            rows = session.execute(
                select(Record.normalized_path, Record.track_total, Record.album).where(
                    Record.normalized_path.in_(part)
                )
            )
            found.update((key, (total or 0, album or "")) for key, total, album in rows)
    return found


def _track_total(service: AutomationService, paths: Iterable[Path]) -> int:
    return max((total for total, _ in _known(service, paths).values()), default=0)


# What the plan calls a song that needs nobody: it is written, or it is right as it is.
_SURE = {"applied", "no_changes", "verified_as_is", "kept_source_version"}
_ALBUM = {"cue_sheet_review_required", "album", "album_artist", "release"}


def _name(context: Context) -> None:
    from beatneat.domain.genre_values import split_genre_values
    from beatneat.domain.tag_editor import TAG_FIELDS

    with running(context.grant) if context.grant else nullcontext():
        result = context.service.plan_full_auto(
            context.paths, is_cancelled=context.ended(), inbox_folder=context.folder.path
        )
    if result.get("cancelled"):
        raise _cut_off(context)
    rows = {Path(row["path"]): row for row in result["items"]}
    if len(rows) != len(result["items"]) or set(rows) != set(context.paths):
        raise Wait("review")
    settings, choices = context.service._settings(), context.choices
    answers = _answers(context.service, context.paths)
    for song in context.tracks:
        song.answer = answers.get(song.path, "")
    for song in context.tracks:
        row = rows[song.path]
        song.plan_again()
        song.settled = ""
        song.reason = _question(context, song, row)
        if song.reason:
            if song.reason == "review":
                song.question = _review_question(context.service, song, row)
            continue
        candidate = (row.get("candidate") or {}).get("id")
        if row["expected_outcome"] != "applied":
            song.settled, song.candidate_id = row["expected_outcome"], candidate
        elif choices.tags:
            fields = row.get("fields") or {}
            song.locks = list(fields.get("lock", []))
            for key, value in fields.get("write", {}).items():
                planned = value.get("planned")
                # Sort names and the like aren't part of the one write.
                if key in song.locks or key not in TAG_FIELDS:
                    continue
                if not isinstance(planned, (str, int)):
                    song.reason = "review"
                    break
                song.fields[key] = (
                    list(split_genre_values((str(planned),))) if key == "genre" else [str(planned)]
                )
            if song.fields:
                song.candidate_id = candidate
            cover = (row.get("cover") or {}).get("action")
            if settings.embed_artwork and cover in {"embed", "discover", "hold", "review"}:
                song.reason = "cover"


def _review_question(service: AutomationService, song: Track, row: Doc) -> str:
    """Save the decision at planning time, independent of subsequent lookups."""
    from beatneat.db.models import InventoryRecordModel as Record
    from beatneat.db.review_repository import IdentificationReviewRepository

    if row.get("route") == "lossless_conversion":
        return "lossless_conversion"
    hold = row.get("hold") or {}
    reason = str(hold.get("reason") or row.get("expected_outcome") or "")
    if reason in words.REVIEW_QUESTIONS:
        return reason
    if row.get("tier") not in {"none", "hidden", "moderate"}:
        # A refusal without an identification result cannot establish an ambiguous match.
        return ""
    with service.session_factory() as session:
        record = session.scalar(
            select(Record).where(Record.normalized_path == normalize_path(song.path))
        )
        if not record:
            return ""
        if record.provider_lookup_state == "no_match" and not record.candidate_count:
            return "no_match"
        if record.candidate_count == 2 and record.review_state == "required":
            pair = IdentificationReviewRepository(session).list_current_candidates(
                song.path, limit=2
            )
            if len(pair) == 2:
                one, two = pair
                if one.title.casefold() == two.title.casefold() and one.artist and two.artist:
                    if one.artist.casefold() != two.artist.casefold():
                        return "two_artists"
                    if one.edition and two.edition and one.edition != two.edition:
                        return "two_versions"
    if row.get("tier") in {"hidden", "moderate"}:
        return "uncertain"
    return ""


def _question(context: Context, song: Track, row: Doc) -> str:
    """Why this song can't go on by itself, or nothing."""

    outcome, hold = row.get("expected_outcome"), row.get("hold") or {}
    if row.get("route") == "source_health" or outcome == "source_recovery_required":
        seen = (hold.get("classification") or {}).get("status")
        stale = seen in {"inventory_stale", "transaction_recovery_pending"}
        return "changed" if stale else "damaged"
    if row.get("inventory_stale"):
        return "changed"
    if row.get("research_due") == "fingerprint":
        return "failed"
    if row.get("research_due"):
        # A source that is silent is no question yet.
        wait = timedelta(days=context.choices.source_retry_days)
        return "source_retry" if song.retry("source", context.now, wait) else "source"
    if not row.get("requires_attention") and outcome in _SURE:
        return ""
    if (
        hold.get("reason") in _ALBUM
        or outcome in _ALBUM
        or context.choices.unsure_album == "whole_album"
    ):
        if Path(song.original).parent != context.folder.path:
            raise Wait("album")
        # Loose songs beside each other are no album.
        return "album"
    return "review"


def _protected(session: Session, row: Any) -> bool:
    from beatneat.db.duplicate_exclusion_repository import protects_copy

    return protects_copy(session, row.id, row.normalized_path)


def _copy_row(row: Any, planned: Mapping[str, Sequence[str]] = MappingProxyType({})) -> Any:
    """A song as Duplicates compares it. ``planned``: the tags it is about to get."""

    from beatneat.application.duplicate_copies import CopyRow

    def text(name: str) -> str | None:
        value = planned.get(name)
        return getattr(row, name) if value is None else "; ".join(value) or None

    def number(name: str) -> int | None:
        value = planned.get(name)
        if value is None:
            return cast("int | None", getattr(row, name))
        return int(value[0]) if value and value[0].isdigit() else None

    return CopyRow(
        record_id=row.id,
        path=row.path,
        size_bytes=row.size_bytes,
        modified_time_ns=row.modified_time_ns,
        title=text("title"),
        artist=text("artist"),
        album=text("album"),
        album_artist=text("album_artist"),
        track_number=number("track_number"),
        track_total=number("track_total"),
        disc_number=number("disc_number"),
        disc_total=number("disc_total"),
        date=None,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        duration=row.duration_seconds,
        bitrate=row.bitrate,
        sample_rate=row.sample_rate,
        channels=row.channels,
        integrity_state=row.audio_integrity_state,
        integrity_findings=None,
        review_state=row.review_state,
    )


def _whole_albums(context: Context, rows: Iterable[tuple[Any, int | None]]) -> None:
    """Remember the songs of whole albums among ``rows``, each with its fingerprint."""

    from beatneat.application.duplicate_albums import album_track
    from beatneat.application.duplicate_copies import AuditSettings
    from beatneat.domain.duplicate_albums import path_key, whole_album_units

    ranking = AuditSettings.from_user_settings(context.service._settings())
    if not ranking.keep_whole_albums:
        return
    songs = {path_key(row.path): (album_track(row), sound) for row, sound in rows}
    for album in whole_album_units(
        (track for track, _sound in songs.values()), min_tracks=ranking.whole_album_min_tracks
    ):
        members = [path_key(path) for path in album.paths]
        sounds = frozenset(songs[member][1] for member in members)
        context.whole.update(dict.fromkeys(members, sounds))
        tracks = tuple(songs[key][0] for key in members)
        for key in members:
            context.members[key] = () if key in context.members else tracks


def _album_scope(context: Context) -> None:
    """Count each matching album once per batch, using the path and fingerprint indexes."""
    from beatneat.db.intake_repository import intake_membership
    from beatneat.db.inventory_scope import library_files
    from beatneat.db.models import InventoryRecordModel as Record

    arrived = {normalize_path(song.path): song for song in context.tracks}
    wanted = select(*(getattr(Record, name) for name in _SONG))
    with context.service.session_factory() as session:
        rows: list[Any] = []
        for keys in batched(arrived, 500):
            rows += session.execute(wanted.where(Record.normalized_path.in_(keys)))
        sounds = {
            row.id: row.current_fingerprint_id if row.fingerprint_state == "ready" else None
            for row in rows
        }
        _whole_albums(
            context,
            ((_copy_row(row, arrived[row.normalized_path].fields), sounds[row.id]) for row in rows),
        )
        fingerprints = set(sounds.values()) - {None}
        if not fingerprints:
            return
        folders: set[Path] = set()
        for ids in batched(fingerprints, 500):
            folders.update(
                Path(path).parent
                for path in session.scalars(
                    select(Record.path).where(
                        Record.current_fingerprint_id.in_(ids),
                        Record.fingerprint_state == "ready",
                        *library_files(session),
                        ~intake_membership(),
                    )
                )
            )
        for folder in folders:
            prefix = normalize_path(folder).rstrip("/\\") + os.sep
            songs = [
                song
                for song in session.execute(
                    wanted.where(
                        Record.normalized_path >= prefix,
                        Record.normalized_path < prefix[:-1] + chr(ord(prefix[-1]) + 1),
                        Record.status != "unavailable",
                    )
                )
                if Path(song.path).parent == folder
            ]
            context.albums[folder] = (
                max([len(songs), *(song.track_total or 0 for song in songs)]),
                sum(song.current_fingerprint_id in fingerprints for song in songs),
            )
            _whole_albums(
                context, ((_copy_row(song), song.current_fingerprint_id) for song in songs)
            )


def _copy_identity(path: Path) -> Any:
    """The library copy as it lies there. If its drive is away, each check looks again."""

    try:
        return capture_source_identity(path)
    except (OSError, ValueError, RuntimeError) as error:
        raise Wait("changed" if path_present(path) else "away") from error


def _same_place(first: CopyRow, second: CopyRow) -> bool:
    from beatneat.application.duplicate_albums import album_track
    from beatneat.domain.duplicate_albums import album_unit_key

    return (
        album_unit_key(album_track(first)) == album_unit_key(album_track(second))
        and (first.disc_number or 1) == (second.disc_number or 1)
        and first.track_number == second.track_number
    )


def _check_album(context: Context, path: str) -> None:
    """An answer may rely on the other tracks only while their file facts still agree."""
    from beatneat.application.duplicate_albums import album_track
    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.automation.intake_operations import _AVAILABLE
    from beatneat.db.models import InventoryRecordModel as Record
    from beatneat.domain.duplicate_albums import path_key

    members = context.members.get(path_key(path), ())
    if not members or len(members) > _LARGEST:
        raise Wait("album_uncertain")
    keys = {normalize_path(Path(member.path)) for member in members}
    with context.service.session_factory() as session:
        rows = session.execute(
            select(*(getattr(Record, name) for name in _SONG)).where(
                Record.normalized_path.in_(keys), Record.status.in_(_AVAILABLE)
            )
        ).all()
    if len(rows) != len(members):
        raise Wait("album_uncertain")
    names = (
        "album",
        "album_artist",
        "artist",
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
    )
    try:
        for row in rows:
            file = Path(row.path)
            stat = file.stat()
            if file.is_symlink() or stat.st_nlink != 1:
                raise Wait("album_uncertain")
            if (stat.st_size, stat.st_mtime_ns) != (row.size_bytes, row.modified_time_ns):
                raise Wait("album_uncertain")
            tags = read_editable_tags(file)
            actual = _copy_row(row, {key: tags.get(key, ()) for key in names})
            if album_track(actual) != album_track(_copy_row(row)):
                raise Wait("album_uncertain")
    except (OSError, ValueError, RuntimeError) as exc:
        raise Wait("album_uncertain") from exc


def _check_replacement(context: Context, old: CopyRow, after: CopyRow, minimum: int) -> None:
    """Count again with the proposed tags, including any different total on this disc."""
    from beatneat.application.duplicate_albums import album_track
    from beatneat.domain.duplicate_albums import path_key, whole_album_units

    if not _same_place(old, after):
        raise Wait("library_short", album=old.album or "")
    members = context.members[path_key(old.path)]
    replacement = replace(album_track(after), path=old.path, folder=old.folder_key)
    units = whole_album_units(
        (replacement if member.path == old.path else member for member in members),
        min_tracks=minimum,
    )
    if len(units) != 1 or len(units[0].paths) != len(members):
        raise Wait("album_uncertain")


def _replacement_fields(song: Track, path: Path, decision: CopyDecision) -> dict[str, list[str]]:
    from beatneat.application.inbox_copies import merged
    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.domain.tag_editor import TAG_FIELDS

    current = read_editable_tags(song.path)
    merged_tags = merged(
        decision,
        read_editable_tags(path),
        {**current, **song.fields},
        locked={k: current.get(k, ()) for k in song.locks},
    )
    return {
        k: list(v)
        for k, v in merged_tags.items()
        if k in TAG_FIELDS and k not in song.locks and tuple(v) != current.get(k, ())
    }


def _compare(context: Context, *, keep: str = "", tags: Any = None) -> None:
    from beatneat.application.audio_origins import AudioOrigins
    from beatneat.application.duplicate_copies import AuditSettings, told_apart
    from beatneat.application.duplicate_recycle import removal_destination
    from beatneat.application.inbox_copies import CopyDecision, LibraryCopy, decide
    from beatneat.automation.intake_operations import _AVAILABLE, _copy_facts
    from beatneat.db.intake_repository import intake_membership
    from beatneat.db.inventory_scope import library_files
    from beatneat.db.models import InventoryRecordModel as Record
    from beatneat.domain.audio_quality import LossyOrigin
    from beatneat.domain.duplicate_albums import path_key
    from beatneat.domain.duplicate_copies import loose_title_key

    service, choices = context.service, context.choices
    if keep:
        choices = replace(choices, copies="both" if keep == "both" else "new", copy_tags=tags)
    settings = service._settings()
    ranking = AuditSettings.from_user_settings(settings)
    with service.session_factory() as session:
        row = session.scalar(
            select(Record).where(Record.normalized_path == normalize_path(context.song.path))
        )
    if row is None or row.fingerprint_state != "ready" or row.current_fingerprint_id is None:
        context.song.question = "copy_check"
        raise Wait("copy")
    origins = AudioOrigins(service.session_factory)
    doubtful: dict[str, LossyOrigin] = {}
    source = _copy_facts(row, origins, doubtful, arrival=True)
    song = context.song
    arrived = _copy_row(row, song.fields)
    mine = loose_title_key(arrived.album)
    together = context.whole.get(path_key(row.path))
    if together:
        song.whole_delivery = True
    with service.session_factory() as session:
        found = session.scalars(
            select(Record)
            .where(
                Record.current_fingerprint_id == row.current_fingerprint_id,
                Record.fingerprint_state == "ready",
                Record.status.in_(_AVAILABLE),
                Record.id != row.id,
                *library_files(session),
                ~intake_membership(),
            )
            .order_by(Record.id)
            .limit(101)
        ).all()
        song.compare_paths = [str(old.path) for old in found]
        if found:
            song.compare_path = str(found[0].path)
        copies = []
        for old in found:
            total, count = context.albums.get(Path(old.path).parent, (0, 0))
            there = context.whole.get(path_key(old.path))
            copies.append(
                LibraryCopy(
                    _copy_facts(old, origins, doubtful),
                    "same_fingerprint",
                    total,
                    count,
                    apart=told_apart(arrived, _copy_row(old), ranking) or "",
                    other_album=not mine or mine != loose_title_key(old.album),
                    gives_album=bool(
                        old.album
                        and choices.tags
                        and "album" not in song.locks
                        and (
                            choices.copy_tags == "old"
                            or (choices.copy_tags == "new_fill_gaps" and not mine)
                        )
                    ),
                    whole=there is not None,
                )
            )
        if any(_protected(session, old) for old in [row, *found]):
            song.question = "locked"
            raise Wait("copy")
    whole_there = bool(
        together
        and copies
        and None not in together
        and together <= context.whole.get(path_key(copies[0].facts.path), frozenset())
    )
    projected = None
    if len(copies) == 1:
        old_row = _copy_row(found[0])
        copy = copies[0]
        missing = song.whole_delivery and (not whole_there or not _same_place(old_row, arrived))
        if not keep:
            # Hints for the waiting list, never permission to act on an old comparison.
            song.library_album = (old_row.album or "") if copy.whole else ""
            song.album_limits = {}
            if missing:
                song.album_limits["old"] = "delivery_short"
            candidate = arrived
            if copy.whole and choices.copy_tags == "new_fill_gaps":
                candidate = replace(
                    arrived,
                    **{
                        key: getattr(old_row, key)
                        for key in ("album", "album_artist", "track_number", "disc_number")
                        if not getattr(arrived, key) and key not in song.locks
                    },
                )
            if copy.whole and choices.copy_tags != "old" and not _same_place(old_row, candidate):
                song.album_limits["new"] = "library_short"
        elif keep != "both":
            if song.whole_delivery:
                _check_album(context, row.path)
            if copy.whole or song.library_album:
                _check_album(context, old_row.path)
            if keep == "old" and missing:
                raise Wait("delivery_short")
            if keep == "new" and (copy.whole or song.whole_delivery):
                library = Path(old_row.path)
                requested = CopyDecision("replace", "your_choice", library, tags)
                projected = _replacement_fields(song, library, requested)
                after = _copy_row(row, projected)
                if copy.whole:
                    # An absent disc number means disc one, not a gap to fill from disc two.
                    if (
                        tags == "old"
                        and not old_row.disc_number
                        and (after.disc_number or 1) != 1
                        and "disc_number" not in song.locks
                    ):
                        projected["disc_number"] = ["1"]
                        after = _copy_row(row, projected)
                    _check_replacement(context, old_row, after, ranking.whole_album_min_tracks)
                if song.whole_delivery and not _same_place(arrived, after):
                    raise Wait("delivery_short")
                # Keep the original title, version and sound checks. Only the place changes.
                positioned = replace(
                    arrived,
                    album=after.album,
                    track_number=after.track_number,
                    disc_number=after.disc_number,
                )
                copies[0] = replace(
                    copy,
                    apart=told_apart(positioned, old_row, ranking) or "",
                    other_album=not _same_place(after, old_row),
                )
    key = row.current_fingerprint_id
    if (
        key in context.recordings
        and context.recordings[key] != song.original
        and not (copies and context.choices.copies == "both")
    ):
        # A second arrival is not a library copy until the first one is filed.
        song.question = "same_delivery"
        raise Wait("copy")
    context.recordings[key] = song.original
    decision = decide(
        source,
        copies,
        choices,
        ranking,
        doubtful=doubtful,
        to_recycle_bin=bool(
            found
            and removal_destination(Path(found[0].path), settings.local_removal_destination)
            == "windows_recycle_bin"
        ),
        keep_old=keep == "old",
        whole=together is not None,
        whole_there=whole_there,
        answered=keep == "new",
    )
    if decision.result == "ask":
        if keep:
            song.question = decision.reason
            raise Wait("copy")
        if len(copies) == 1 and decision.library_path is not None:
            song.compare_path = str(decision.library_path)
            song.question = _copy_question(
                source,
                copies[0].facts,
                decision.reason,
                AuditSettings.from_user_settings(settings),
                bool(doubtful),
            )
        elif len(copies) > 1:
            song.question = "several_copies"
        raise Wait("copy")
    song.copy_choice = {}
    if decision.library_path is None:
        return
    path = decision.library_path
    identity = _copy_identity(path)
    if (identity.size_bytes, identity.modified_time_ns) != (
        found[0].size_bytes,
        found[0].modified_time_ns,
    ):
        raise Wait("changed")
    # Looked at before the tags are written, so that every answer is still possible.
    goes = {"replace": (song.path, path), "leave": (path, song.path)}.get(decision.result)
    if goes and keep != "old" and _copies(service).leaves_stars(*goes):
        song.question = "old_stars" if decision.result == "replace" else "new_stars"
        raise Wait("copy")
    song.copy_choice = {
        "result": decision.result,
        "library_path": str(path),
        "reason": decision.reason,
        "tags_from": decision.tags_from,
        "digest": identity.sha256_hex,
        "fingerprint": key,
        "whole": copies[0].whole,
    }
    if decision.result == "replace":
        if not context.choices.move:
            raise Wait("copy")
        if context.choices.tags or keep:
            song.fields = (
                projected if projected is not None else _replacement_fields(song, path, decision)
            )
            if song.fields and "write" in song.done:
                raise Wait("copy")  # Its one write is done. The tags of the copy would be lost.
            if song.fields:
                song.settled = ""


def _copy_question(
    source: CopyFacts, old: CopyFacts, reason: str, ranking: AuditSettings, doubtful: bool
) -> str:
    from beatneat.domain.duplicate_copies import TIE_BREAK_CRITERIA, durations_agree, rank_copies

    if reason != "your_choice":
        return reason
    if source.duration is None or old.duration is None:
        return "length_unknown"
    if not durations_agree(source.duration, old.duration, ranking.tolerance):
        return "other_length"
    if doubtful or (source.sound is not None and source.sound.changed):
        return "unclear"
    winner, other = rank_copies(
        [source, old],
        order=ranking.quality_order,
        priority=ranking.location_priority,
        prefer_fitting_folders=False,
        quality=ranking.quality,
    )
    if other.decided_by in TIE_BREAK_CRITERIA:
        return "equal"
    if not other.decided_by:
        return "unclear"
    return "better" if winner.facts.path == source.path else "old_better"


def _repair(context: Context) -> Doc | None:
    if not context.choices.repair or context.song.path.suffix.lower() != ".mp3":
        return None
    service = context.service
    header = service.preview_duration_header_repair(context.paths)
    state = header["items"][0]["status"]
    if state not in {"ready", "not_needed"}:
        raise Wait("repair")
    frame = service.preview_truncated_frame_repair(context.paths)
    if frame["items"][0].get("message"):
        raise Wait("repair")
    if state == "ready" or frame["repairable_count"]:
        return {
            "header": header["confirmation_id"] if state == "ready" else None,
            "frame": frame["preview_id"] if frame["repairable_count"] else None,
        }
    return None


def _fix(context: Context, plan: Doc) -> Doc:
    from beatneat.automation.media_server_operations import _active_writes, _Capture

    service = context.service
    receipts = context.song.kept
    token = _active_writes.set(_Capture(service, None, False))
    try:
        if plan["header"]:
            result = service.execute_duration_header_repair(
                context.paths, confirmation_id=plan["header"]
            )
            if result["repaired_count"] != 1 or not result.get("run_id"):
                raise Wait("repair")
            receipts["header"] = result["run_id"]
            context.song.seen(capture_source_identity(context.song.path))
            context.save()
            context.check()
            frame = service.preview_truncated_frame_repair(context.paths)
            plan["frame"] = frame["preview_id"] if frame["repairable_count"] else None
        if plan["frame"]:
            context.check()
            result = service.execute_truncated_frame_repair(context.paths, plan["frame"])
            if result["repaired_count"] != 1:
                raise Wait("repair")
            receipts["frame"] = result["items"][0]["operation_id"]
            context.song.seen(capture_source_identity(context.song.path))
    finally:
        _active_writes.reset(token)
    return receipts


def _settle_repair(context: Context) -> bool:
    """Follow the two repair journals from the bytes before the stop to those that lie there."""

    from beatneat.db.audio_repair_repository import DONE, AudioRepairRepository

    service, song = context.service, context.song
    present = capture_source_identity(song.path)
    headers = service._audio_repairs()._journal().scope_entries([str(song.path)])
    with service.session_factory() as session:
        frames = AudioRepairRepository(session).list_for_path(song.path)
    if any(item.state not in {DONE, "rolled_back"} for item in frames) or any(
        entry.state in {"STARTED", "STAGED", "ORIGINAL_RECOVERED"} for entry in headers
    ):
        return False
    made: dict[str, tuple[str, str, str]] = {
        str(entry.started["sha256"]): ("header", entry.run_id, str(entry.outcome.get("sha256")))
        for entry in headers
        if entry.state == "REPAIRED"
    }
    made |= {
        item.before_sha256: ("frame", item.operation_id, item.after_sha256)
        for item in frames
        if item.state == DONE and item.undone_at is None
    }
    digest, receipts = song.digest, dict(song.kept)
    for _ in range(2):
        if digest == present.sha256_hex or digest not in made:
            break
        kind, receipt, digest = made[digest]
        receipts[kind] = receipt
    if digest != present.sha256_hex:
        return False
    song.kept = receipts
    song.seen(present)
    return True


def _undo_repair(service: AutomationService, receipt: Doc) -> bool:
    from beatneat.db.audio_repair_repository import AudioRepairRepository

    if "frame" in receipt:
        with service.session_factory() as session:
            saved = AudioRepairRepository(session).get(receipt["frame"])
        if (saved is None or saved.undone_at is None) and service.undo_truncated_frame_repair(
            receipt["frame"]
        ).get("outcome") != "undone":
            return False
    if "header" in receipt:
        result = service.undo_lossless_repairs(run_id=receipt["header"])
        # Taken back now, or already before a stop.
        return result.get("undone_count") == 1 or any(
            item.get("already_undone") for item in result.get("results", ())
        )
    return True


def _measure(context: Context) -> None:
    service, song, choices = context.service, context.song, context.choices
    from beatneat.audio.inbox_writer import occupied_musical_fields

    found: Doc = {}
    occupied = occupied_musical_fields(song.path) if choices.tempo_key or choices.mood else set()
    # A song whose tempo, key or mood can't be measured is still a finished song: a format that
    # can't hold them, a very short song, an add-on that was removed.
    if choices.tempo_key and not {"bpm", "initial_key"} <= occupied:
        try:
            tempo = service.measure_tempo_key(song.path, compare_tags=True)
            found.update(tempo["tag_comparison"]["proposed"])
        except (ValueError, RuntimeError, OSError) as error:
            diagnostic_event("inbox_tempo_left_out", error=type(error).__name__)
    if choices.mood and "mood" not in occupied:
        try:
            mood = service.preview_mood(song.path, expected_sha256=song.digest)
            found.update(mood["proposed"])
        except (ValueError, RuntimeError, OSError) as error:
            diagnostic_event("inbox_mood_left_out", error=type(error).__name__)
    for key, value in found.items():
        if key in {"bpm", "initial_key", "mood"} - occupied and key not in song.locks:
            song.fields[key] = [str(value)]
    if choices.loudness == "playback_tags":
        levels = service.preview_loudness_tags(context.paths)
        if levels.get("skipped") or levels.get("album_holds"):
            raise Wait("review")
        for item in levels["items"]:
            if (
                Path(item["path"]) != song.path
                or item["sha256"] != song.digest
                or "loudness" in song.locks
            ):
                raise Wait("changed")
            song.gain = item["after"]


def _write(context: Context) -> InboxPreview | None:
    from beatneat.application.mutation_plan import (
        keep_artist_list_version,
        matroska_choices,
        wav_info_choices,
    )
    from beatneat.audio.tag_editor import read_editable_tags
    from beatneat.domain.loudness import LoudnessTags
    from beatneat.domain.tag_editor import TagPatch

    song = context.song
    if not song.fields and not song.gain and not song.copy_choice.get("cover_from_old"):
        _close_proposal(context)
        return None
    source = capture_source_identity(song.path)
    if source.sha256_hex != song.digest:
        raise Wait("changed")
    record = context.service._inventory_records(context.paths, maximum=1)[0]
    settings = context.service._settings()
    # Saved before the write begins, so that a stop can be settled from the journal.
    song.intent = str(uuid4())
    artwork = provenance = None
    if song.copy_choice.get("cover_from_old"):
        from beatneat.automation.inbox_answer import artwork_of

        artwork, provenance = artwork_of(song)
    tags = {key: tuple(value) for key, value in song.fields.items()}
    for number, total in (("track_number", "track_total"), ("disc_number", "disc_total")):
        # A number and its total are one value in the file. The other half stays as it is.
        if (number in tags) != (total in tags):
            missing = total if number in tags else number
            tags[missing] = read_editable_tags(song.path).get(missing, ())
    choice = InboxSong(
        keep_artist_list_version=keep_artist_list_version(song.path, settings),
        **wav_info_choices(song.path, settings),
        **matroska_choices(song.path, settings),
        decision_id=song.intent,
        source=source,
        artwork=artwork,
        provenance=provenance,
        title=record.title or song.path.stem,
        artist=record.artist or "",
        tags=TagPatch.from_mapping(tags) if tags else None,
        loudness=LoudnessTags.from_document(song.gain) if song.gain else None,
    )
    (preview,) = plan_inbox_writes(
        [choice], library_root=context.folder.path, backup_root=context.service._backup_root()
    )
    if preview.omitted or preview.manifest is None:
        raise Wait("review")
    return preview


def _close_proposal(context: Context) -> None:
    """A song that is right as it is leaves Review, as after Full Auto. No file changes."""

    service, song = context.service, context.song
    if not song.settled or not context.choices.tags:
        return
    record = service._inventory_records(context.paths, maximum=1)[0]
    if str(getattr(record, "review_state", "")) != "required":
        return
    try:
        if song.settled == "no_changes":
            if song.candidate_id:
                service.approve(song.path, song.candidate_id, decision_origin="full_auto")
        elif service._full_auto_settle_hold(song.path, record) is None:
            service._full_auto_verify_as_is(song.path, record)
    except (ValueError, RuntimeError) as error:
        diagnostic_event("inbox_proposal_left_open", error=type(error).__name__)


def _apply_tags(context: Context, preview: InboxPreview) -> Doc:
    from beatneat.application.file_projection import FileProjectionService
    from beatneat.application.mutation_plan import MutationAuthorization
    from beatneat.application.review_tag_history import finish_tag_writes
    from beatneat.db.file_transaction_repository import FileTransactionEventStore
    from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
    from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.domain.identification import INBOX_WRITE_PROVIDER

    manifest = preview.manifest
    if not manifest:
        raise Wait("review")
    sessions = context.service.session_factory
    candidate = context.song.candidate_id or f"inbox:{manifest.decision_id}"
    authority = MutationAuthorization(manifest.manifest_id, True, False, candidate)
    with sessions.begin() as session:
        context.guard(session)
        row = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(preview.source.path)
            )
        )
        if not row or (row.size_bytes, row.modified_time_ns) != (
            preview.source.size_bytes,
            preview.source.modified_time_ns,
        ):
            raise Wait("changed")
        if context.song.candidate_id:
            try:
                IdentificationReviewRepository(session).inbox_proposal(context.song.path, candidate)
            except ValueError as error:  # the person decided something else meanwhile
                raise Wait("review") from error
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=context.song.run_id,
                inventory_record_id=row.id,
                candidate_id=candidate,
                path=row.path,
                decision="approved",
                # The schema distinguishes manual from automatic. The provider identifies
                # the Inbox folder, and the run binds its permission to the arrival.
                origin="full_auto",
                provider=INBOX_WRITE_PROVIDER,
                provider_recording_id=manifest.manifest_id,
                keep_current_filename=True,
                proposed_title=manifest.managed_values.title,
                proposed_artist=manifest.managed_values.artist,
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authority)
    context.check()
    receipt = MetadataMutationExecutor(event_store=FileTransactionEventStore(sessions)).apply(
        manifest=manifest, authorization=authority, artwork=preview.artwork
    )
    FileProjectionService(session_factory=sessions).project(receipt.operation_id)
    finish_tag_writes(sessions, [receipt], history=False)
    context.song.seen(capture_source_identity(receipt.target_path))
    context.song.tags_read = _file_tags(receipt.target_path)
    return {"operation_id": receipt.operation_id}


def _settle_write(context: Context) -> bool:
    """The journal of file changes knows whether this song was written."""

    from beatneat.application.file_projection import FileProjectionService
    from beatneat.application.metadata_mutation import receipt_from_event
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    song, sessions = context.song, context.service.session_factory
    last = (
        FileTransactionEventStore(sessions).latest_apply_for_decision(song.intent)
        if song.intent
        else None
    )
    present = capture_source_identity(song.path)
    if last is None or last.event_type in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}:
        return present.sha256_hex == song.digest
    if last.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
        return False
    receipt = receipt_from_event(last, verify_current_files=False)
    if present.sha256_hex != receipt.after.sha256_hex:
        return False
    FileProjectionService(session_factory=sessions).project(last.operation_id)
    song.seen(present)
    song.done["write"] = {"operation_id": last.operation_id}
    return True


def _verified(context: Context, receipt: Doc) -> bool:
    if receipt.get("copy") == "leave":
        return (
            _gone(context.song.path)
            and _copies(context.service).settled_leave(context.song.intent, context.song.path)
            is not None
        )
    return bool(
        receipt and capture_source_identity(context.song.path).sha256_hex == context.song.digest
    )


def _undo_tags(service: AutomationService, receipt: Doc) -> bool:
    from beatneat.db.file_transaction_repository import FileTransactionEventStore

    store = FileTransactionEventStore(service.session_factory)
    if any(
        event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
        for event in store.undo_heads(receipt["operation_id"])
    ):
        return True  # taken back before a stop
    return bool(service.undo_review_apply(receipt["operation_id"]).get("operation_id"))


def _move(service: AutomationService) -> Any:
    return import_module("beatneat.application.inbox_move").InboxMove(service.session_factory)


def _copies(service: AutomationService) -> Any:
    from beatneat.application.inbox_copies import InboxCopies

    def listed(path: Path) -> bool:
        record = service._inventory_records([path], maximum=1)[0]
        identity = capture_source_identity(path)
        if (record.size_bytes, record.modified_time_ns) != (
            identity.size_bytes,
            identity.modified_time_ns,
        ):
            return False
        settings = service._settings()
        if settings.plex_enabled:
            if settings.plex_sync_mode != "automatic":
                return False
            result = service._plex_folder_rescan().run([path], kind="restored", origin="Inbox")
            if not result.get("verified"):
                return False
        # Do not retire the original on the strength of a queued server notice.
        return not service.media_server_operations.enabled()

    return InboxCopies(service, filed=listed)


def _decision(context: Context) -> Any:
    from beatneat.application.inbox_copies import CopyDecision
    from beatneat.db.models import InventoryRecordModel as Record

    choice = context.song.copy_choice
    old = Path(choice["library_path"])
    if _copy_identity(old).sha256_hex != choice["digest"]:
        raise Wait("changed")
    with context.service.session_factory() as session:
        records = session.scalars(
            select(Record).where(
                Record.normalized_path.in_([normalize_path(old), normalize_path(context.song.path)])
            )
        ).all()
        if len(records) != 2 or any(
            row.fingerprint_state != "ready"
            or row.current_fingerprint_id != choice["fingerprint"]
            or _protected(session, row)
            for row in records
        ):
            raise Wait("copy")
    return CopyDecision(choice["result"], choice["reason"], old, choice["tags_from"])


def _file(context: Context, *, answering: bool = False) -> Any:
    song = context.song
    choice = song.copy_choice
    if choice.get("result") == "leave":
        _decision(context)
        song.intent = uuid4().hex
        return song.intent
    if not context.choices.move:
        return None
    destination = context.choices.destination
    if not destination or not context.grant:
        raise Wait("destination")
    if choice:
        plan = _copies(context.service).preview_move(
            _decision(context),
            song.path,
            destination=destination,
            grant=context.grant,
            projected=song.fields if answering else None,
        )
    else:
        preview = _move(context.service).preview(
            context.paths, destination=destination, grant=context.grant
        )
        if preview.skipped or preview.playlist_problems or preview.numbered_names:
            raise Wait("destination")
        plan = preview.plan
    if len(plan.members) != 1:
        raise Wait("copy" if choice else "destination")
    member = plan.members[0]
    if (
        member.source.path != song.path
        or member.source.sha256_hex != song.digest
        or not member.target_path.is_relative_to(destination)
    ):
        raise Wait("changed")
    if choice.get("result") == "replace" and choice.get("whole"):
        # The place of its library copy, or the whole album would be in two folders.
        old = Path(choice["library_path"])
        if normalize_path(member.target_path.parent) != normalize_path(old.parent):
            raise Wait("album_folder" if answering else "copy")
    if (
        song.copy_choice.get("answered")
        and not answering
        and (
            song.copy_answer.get("target") != str(member.target_path)
            or song.copy_answer.get("same_name", False) != plan.waits_for_copy
        )
    ):
        raise Wait("destination")
    if context.confirmed and context.confirmed.get((song.run_id, song.line, song.original)) != str(
        member.target_path
    ):
        raise Wait("destination")
    if plan.waits_for_copy:
        if choice.get("result") != "replace" or plan.inbox.replaces.digest != choice["digest"]:
            raise Wait("changed")
        # The move's final plan ID will include the removal that freed this name.
        song.intent = "same:" + uuid4().hex
    else:
        song.intent = plan.plan_id
    return plan


def _file_apply(context: Context, plan: Any) -> Doc:
    from beatneat.application.duplicate_recycle import AnsweredRemoval, answered_removal

    song = context.song
    kind = song.copy_choice.get("result")
    if song.copy_choice.get("answered") and kind in {"leave", "replace"}:
        answer = song.copy_answer
        if (
            answer["choice"] != song.copy_choice
            or answer["line"] != song.line
            or answer["run"] != song.run_id
        ):
            raise Wait("changed")
        old = answer["library"]
        library = Path(old["path"])
        previous = (old["size"], old["sha256"])
        current = (song.size, song.digest)
        if kind == "leave":
            pair = AnsweredRemoval(song.path, current, library, previous, answer["rules"])
        elif plan.waits_for_copy:
            if (
                not answer.get("same_name")
                or not answer.get("digest")
                or not song.intent.startswith("same:")
                or answer["target"] != str(plan.members[0].target_path)
                or answer["incoming"]["path"] != str(song.path)
            ):
                raise Wait("changed")
            pair = AnsweredRemoval(
                library,
                previous,
                song.path,
                current,
                answer["rules"],
                song.intent,
                answer["digest"],
            )
        else:
            pair = AnsweredRemoval(
                library, previous, plan.members[0].target_path, current, answer["rules"]
            )
        with answered_removal(pair):
            return _carry_out_file(context, plan)
    return _carry_out_file(context, plan)


def _carry_out_file(context: Context, plan: Any) -> Doc:
    service, song = context.service, context.song
    if not context.grant:
        raise Wait("permission")
    kind = song.copy_choice.get("result")
    if kind == "leave":
        left = _copies(service).leave(
            _decision(context), song.path, grant=context.grant, intent=plan
        )
        if left.result != "leave" or not left.removal:
            raise Wait("copy")
        return {"operation_id": left.removal, "copy": "leave"}
    with service._plex_playlists().scope([song.path], operation_kind="library.rename") as carry:
        if kind:
            copies = _copies(service)
            file_copy = copies.beside if kind == "both" else copies.replace
            made = file_copy(
                _decision(context),
                song.path,
                destination=context.choices.destination,
                grant=context.grant,
                expected=plan,
                **({"intent": song.intent} if plan.waits_for_copy else {}),
            )
            if made.result != kind or made.path != plan.members[0].target_path or not made.move:
                if made.result == "ask" and (made.move or made.removal) and made.path:
                    # One write still stands. Keep the intent open for recovery and name
                    # the actual places without treating a partial receipt as a finished move.
                    song.copy_choice["blocked_path"] = str(made.path)
                raise Wait("copy")
            receipt = {"operation_id": made.move, "copy": kind, "removal": made.removal}
        else:
            result = _move(service).execute(plan, confirmation_id=plan.plan_id, grant=context.grant)
            if result.plan != plan:
                raise Wait("interrupted")
            receipt = {"operation_id": result.operation_id}
        carry.moved(song.path, plan.members[0].target_path)
    song.current = str(plan.members[0].target_path)
    info = song.path.stat()
    song.size, song.modified = info.st_size, info.st_mtime_ns
    return receipt


def _settle_file(context: Context) -> bool:
    song = context.song
    kind = song.copy_choice.get("result")
    if kind == "leave":
        left = _copies(context.service).settled_leave(song.intent, song.path)
        if left is None:
            return not _gone(song.path)
        if not _gone(song.path):
            return False
        song.done["file"] = {"operation_id": left.removal, "copy": "leave"}
        song.state = "removed_as_copy"
        return True
    if kind == "replace" and song.intent.startswith("same:"):
        found = _copies(context.service).settled_name(
            song.intent,
            song.path,
            song.digest,
            Path(song.copy_choice["library_path"]),
            song.copy_choice["digest"],
            answer=song.copy_answer.get("digest") if song.copy_choice.get("answered") else None,
        )
    else:
        found = _move(context.service).settle(song.intent) if song.intent else False
    if isinstance(found, bool):
        return False
    if found is not None:
        member = found.plan.members[0]
        if member.source.path != song.path or member.source.sha256_hex != song.digest:
            return False
        receipt: Doc = {"operation_id": found.operation_id}
        if kind == "replace":
            combined = _copies(context.service).receipt(found.operation_id)
            if not combined or not combined.removal:
                return False
            receipt.update(copy=kind, removal=combined.removal)
        song.current = str(member.target_path)
        song.seen(capture_source_identity(song.path))
        song.done["file"] = receipt
    return True


def _undo_file(service: AutomationService, receipt: Doc) -> bool:
    """The song goes back, and so does its library copy. Playlists that changed since stay as they
    are: ``receipt`` names them."""

    operation = receipt["operation_id"]
    copies = _copies(service)
    made = copies.receipt(operation)
    if receipt.get("copy") == "leave":
        if made is None or made.result != "leave":
            return False
        receipt["playlists_left"] = copies.undo(made)
        return True
    if copies.undone(operation):  # by an Undo that a stop cut off
        receipt["playlists_left"] = copies.undo(made) if made is not None else []
        return True
    result = service.undo_filename_rename(operation)
    receipt["playlists_left"] = list(result.get("playlists_left") or ())
    return bool(result.get("operation_id"))


def _tell(context: Context) -> list[str] | None:
    ids = [
        str(value)
        for song in context.tracks
        for receipt in song.done.values()
        for key, value in receipt.items()
        if key in {"operation_id", "frame"}
    ]
    return ids if ids and context.service.media_server_operations.enabled() else None


def _notify(context: Context, ids: list[str]) -> Doc:
    try:
        return context.service.media_server_operations.refresh_receipts(ids, automatic=True)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        diagnostic_event("inbox_servers_not_told", error=type(error).__name__)
        return {"status": "unavailable"}


def _again(context: Context) -> bool:
    """Telling a server twice does no harm."""

    return True


def _told(context: Context, receipt: Doc) -> bool:
    """A server that doesn't answer finds the song itself later. No song waits for that."""

    return True


_ADD = "playlists.songs.add."


def _target_key(context: Context, program: str) -> str:
    """The place of the ID of the playlist that this folder made in ``program``.

    It outlives the permission: a program that has a playlist with this name already lets nobody
    make a second one.
    """

    choices = context.choices
    return _key("playlist", context.folder.path, program, choices.playlist, choices.playlist_folder)


def _playlist(context: Context) -> list[tuple[str, Doc]] | None:
    choices = context.choices
    if not choices.playlist and not choices.playlist_ids:
        return None
    if not choices.playlist_programs:
        raise Wait("playlist")
    plans: list[tuple[str, Doc]] = []
    for program in dict.fromkeys(choices.playlist_programs):
        missing = [song for song in context.tracks if program not in song.programmes]
        if not missing:
            continue
        request: Doc = {"program": "file" if program == "playlist_file" else program}
        if program == "playlist_file":
            if not choices.playlist_folder or not choices.playlist_folder.is_absolute():
                raise Wait("playlist_folder")
            request["folder"] = str(choices.playlist_folder)
        with context.service.session_factory() as session:
            saved = _load(session, _target_key(context, program))
        target = dict(choices.playlist_ids).get(program) or saved.get("playlist_id")
        if not target and saved.get("addition_id"):
            target = _began(context.service, saved["addition_id"])
            if target is None:
                _later(context, missing)
                continue
        if (
            target
            and program == "playlist_file"
            and choices.playlist
            and not path_present(Path(request["folder"]) / f"{target}.m3u8")
        ):
            target = ""  # Undo, or the person, took the whole file away. It begins anew.
        if target:
            request["playlist_id"] = target
        elif choices.playlist:
            request["name"] = choices.playlist
        else:
            raise Wait("playlist")
        preview = context.service.invoke(
            _ADD + "preview", request | {"paths": [song.current for song in missing]}
        )
        if unknown := set(preview.get("unknown_paths") or ()):
            # The program doesn't know these songs yet. The others don't wait for them.
            _later(context, [song for song in missing if song.current in unknown])
            known = [song.current for song in missing if song.current not in unknown]
            if not known:
                continue
            preview = context.service.invoke(_ADD + "preview", request | {"paths": known})
        if preview["status"] == "ready":
            paths = [song.current for song in missing if song.current not in unknown]
            plans.append((program, preview | {"paths": paths}))
        elif preview["status"] in {"unavailable", "pending"}:
            _later(context, missing)
        elif preview["status"] != "unchanged":
            raise Wait("playlist")
    return plans or None


def _began(service: AutomationService, addition: str) -> str | None:
    """Playlist of an addition that a stop cut off before its song was saved. "" when it never
    began or made none, None while that is open. Never found by a matching display name."""

    from beatneat.automation.playlist_add_operations import recover_additions
    from beatneat.db.playlist_additions import Additions

    history = Additions(service.session_factory)
    if addition in history.pending():
        recover_additions(service)
    if bound := history.target(addition):
        return bound[0]
    if addition in history.pending():
        return None
    added = history.added(addition)
    return added[0] if added else ""


def _later(context: Context, tracks: Sequence[Track]) -> None:
    """The other program is off or doesn't know the songs yet. That is no question for a while."""

    wait = timedelta(hours=context.choices.playlist_wait_hours)
    for track in tracks:
        retry = track.retry("playlist", context.now, wait)
        track.reason = "playlist_retry" if retry else "playlist"


def _add(context: Context, plans: list[tuple[str, Doc]]) -> Doc:
    from beatneat.application.playlist_additions import remember_created

    def remember(operation: str, target: str) -> None:
        if operation != plan["addition_id"]:
            raise Wait("playlist")
        with context.service.session_factory.begin() as session:
            if not context.permit.holds_in(session):
                raise Stop("not_writer")
            _save(session, key, {"addition_id": operation, "playlist_id": target})

    for program, plan in plans:
        context.check(songs=False)
        key = _target_key(context, program)
        with context.service.session_factory.begin() as session:
            context.guard(session)
            _save(
                session,
                key,
                {"addition_id": plan["addition_id"], "playlist_id": plan.get("playlist_id")},
            )
        for track in context.tracks:
            if track.current in plan["paths"]:
                begun = {**track.kept.get("begun", {}), program: plan["addition_id"]}
                track.kept = {"begun": begun}
        context.save(intent=True)
        with remember_created(remember):
            result = context.service.invoke(
                _ADD + "execute", {"confirmation_id": plan["confirmation_id"]}
            )
        if result.get("addition_id") != plan["addition_id"]:
            raise Wait("playlist")
        target = result.get("playlist_id")
        if target:
            if plan.get("playlist_id") and target != plan["playlist_id"]:
                raise Wait("playlist")
            remember(plan["addition_id"], target)
        if result["status"] not in {"added", "partial"}:
            raise Wait("playlist")
        partial = result["status"] == "partial" or result.get("added", plan["new"]) != plan["new"]
        for track in context.tracks:
            if track.current not in plan["paths"]:
                continue
            track.programmes.setdefault(program, result["addition_id"])
            track.shared_playlist |= len(context.tracks) > 1
            if partial:
                track.reason = "playlist"
        context.save(intent=True)
    added = (value for song in context.tracks for value in song.programmes.values())
    return {"additions": list(dict.fromkeys(added)), "shared": len(context.tracks)}


def _added(context: Context, receipt: Doc) -> bool:
    return bool(receipt["additions"])


def _settle_playlist(context: Context) -> bool:
    """The journal of additions, after the program itself was asked about those without an end."""

    from beatneat.automation.playlist_add_operations import recover_additions
    from beatneat.db.playlist_additions import Additions

    song, sessions = context.song, context.service.session_factory
    history = Additions(sessions)
    for program, begun in song.kept.get("begun", {}).items():
        if program in song.programmes:
            continue
        if begun in history.pending():
            recover_additions(context.service)
            if begun in history.pending():
                return False
        if (added := history.added(begun)) is None:
            continue  # it never began, or nothing came of it
        plan = history.load(begun)
        if len(added[1]) != len(plan["items"]):
            return False
        song.programmes[program] = begun
        song.shared_playlist |= len(plan["request"]["paths"]) > 1
    song.kept = {}
    return True


def _undo_playlist(service: AutomationService, receipt: Doc) -> bool:
    for confirmation in receipt["confirmations"]:
        result = service.invoke(_ADD + "undo.execute", {"confirmation_id": confirmation})
        if result.get("status") != "undone":
            return False
    return True


def steps() -> tuple[Step, ...]:
    # Part 1 calls identification "name" and the final naming and folder step "file".
    return (
        Step("landed"),
        Step("read", _read),
        Step("name", _name),
        Step("compare", _compare),
        Step("repair", _repair, _fix, _verified, _undo_repair, _settle_repair),
        Step("measure", _measure),
        Step("write", _write, _apply_tags, _verified, _undo_tags, _settle_write),
        Step("file", _file, _file_apply, _verified, _undo_file, _settle_file),
        Step("tell", _tell, _notify, _told, settle=_again, songs=False),
        Step("playlist", _playlist, _add, _added, _undo_playlist, _settle_playlist, songs=False),
    )


def step_names() -> tuple[str, ...]:
    return tuple(step.name for step in steps())


def _refused(error: BaseException | None) -> bool:
    """Whether the permission is behind an error. The writers pack it into their own."""

    while error is not None and not isinstance(error, PermissionRefusedError):
        error = error.__cause__ or error.__context__
    return error is not None


def _settled(context: Context, step: Step) -> bool:
    """Ask the journal of this step what a stop left open. False: some song can't be told."""

    clear = True
    with recovery_run():  # Each drive is asked once, not for every song of an album.
        for track in context.tracks:
            if not track.pending:
                continue
            try:
                known = track.pending == step.name and step.settle(replace(context, tracks=[track]))
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                diagnostic_event(
                    "inbox_step_not_settled", step=step.name, error=type(error).__name__
                )
                known = False
            if known:
                track.pending = track.intent = ""
                if step.name in track.done:
                    track.step = step.name
            clear = clear and known
    return clear


def _attempt(context: Context, step: Step) -> None:
    try:
        context.perform(step)
        return
    except (Stop, InterruptedError):
        raise
    except Wait as error:
        reason = error.reason
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        diagnostic_event("inbox_step_failed", step=step.name, error=type(error).__name__)
        away = is_away(error) or _library_away(context.service, context.choices)
        reason = "away" if away else "failed"
    if any(track.pending for track in context.tracks):
        if not _settled(context, step):
            reason = _unclear(context.song, away=reason == "away")
        elif step.name == "playlist":
            _later(context, context.tracks)
            reason = context.song.reason
        elif all(step.name in track.done for track in context.tracks):
            context.save()  # it was saved after all
            return
    context.wait(reason)


def _unclear(track: Track, *, away: bool = False) -> str:
    if track.pending == "file" and track.copy_choice.get("blocked_path"):
        return "copy_recovery"  # Its sentence says where both songs are.
    if away:
        return "away"
    return "write_interrupted" if track.pending == "write" else "interrupted"


def _paused(context: Context) -> None:
    if context.choices.pause_full_screen and app_fills_screen():
        raise Stop("screen")


def _parts(context: Context, folder: Path) -> Iterator[tuple[list[Track], int]]:
    """The songs that belong together, and when the last of them came."""

    if folder != context.folder.path:
        yield context.tracks, context.changed.get(folder, 0)
        return
    # Songs beside each other in the Inbox folder itself belong together by their album.
    if not _track_total(context.service, context.paths):
        return
    rows = _known(context.service, context.paths)
    parts: dict[str, list[Track]] = defaultdict(list)
    for track in context.tracks:
        parts[rows.get(normalize_path(track.path), (0, ""))[1].casefold()].append(track)
    present = int(context.now.timestamp() * 1e9)
    for album, tracks in parts.items():
        came = [
            stamp
            for track in tracks
            if (facts := path_facts(track.path)) and (stamp := facts.changed_unix_ns) <= present
        ]
        yield tracks, max(came, default=0) if album else 0


def _run(context: Context, order: tuple[Step, ...], only: str) -> None:
    service, folder = context.service, context.folder
    choice = folder.choices
    table = {step.name: step for step in order}
    groups: dict[Path, list[Track]] = defaultdict(list)
    for track in context.tracks:
        groups[Path(track.original).parent].append(track)
    for parent, group in groups.items():
        for name in ("read", "name"):
            ready = [t for t in group if t.state == "working" and name not in t.done]
            if ready:
                if stop := context.halted():
                    raise Stop(stop)
                _attempt(replace(context, tracks=ready), table[name])
        fresh = [
            t
            for t in group
            if t.state == "working" and "compare" not in t.done and not t.changed_files()
        ]
        if parent in context.changed and len(fresh) == len(group):
            for part, came in _parts(replace(context, tracks=group), parent):
                total = _track_total(service, [song.path for song in part])
                last = came + choice.album_wait_minutes * 60_000_000_000
                if total > len(part) and last > int(context.now.timestamp() * 1e9):
                    replace(context, tracks=part).wait("album_wait")
    if choice.copies in {"ask", "better", "new"} and not only:
        _album_scope(context)
    stop_reading = context.ended()
    position = 0
    for group in groups.values():
        for track in group:
            if stop_reading() and (stop := context.halted()):
                raise Stop(stop)
            one = replace(context, tracks=[track], progress=position if only else 0)
            position += 1
            if track.state != "working":
                continue
            if track.reason:
                one.wait(track.reason)
            elif "compare" not in track.done:
                _attempt(one, table["compare"])
            if only and track.state == "working":
                one.wait(only)
    if only:
        return

    cut = next(i for i, step in enumerate(order) if step.name == "compare")
    failures = 0
    limit = service._settings().batch_failure_limit
    started = monotonic()
    for position, track in enumerate(context.tracks):
        remaining = len(context.tracks) - position
        estimate = round((monotonic() - started) * remaining / position) if position else None
        if _clock(service, folder.path, seconds_left=estimate).get("paused"):
            raise Stop("person")
        _paused(context)
        one = replace(context, tracks=[track], progress=position)
        if track.state == "working":
            for step in order[cut + 1 :]:
                if step.name == "tell" or track.state != "working":
                    break
                if track.copy_choice.get("result") == "leave" and step.name != "file":
                    continue
                if step.name not in track.done:
                    _attempt(one, step)
        if track.reason in {"failed", "write_interrupted"}:
            failures += 1
            if failures >= limit:
                raise Stop("failures")
    if _clock(service, folder.path).get("paused"):
        raise Stop("person")
    _paused(context)
    for name in ("tell", "playlist"):
        eligible = [t for t in context.tracks if t.state == "working" and name not in t.done]
        if eligible:
            _attempt(replace(context, tracks=eligible, progress=len(context.tracks)), table[name])


def _too_many(session: Session, folder: InboxFolder) -> bool:
    """More songs in one day than the person allowed. Giving the permission again is the answer:
    then only what came later counts."""

    songs = InboxRepository(session).today(folder.path, since=folder.given_at)
    return songs > folder.choices.daily_limit


def _early(state: Doc, choices: InboxChoices, now: datetime) -> bool:
    if not state.get("next"):
        return False
    due = datetime.fromisoformat(state["next"])
    # A time farther away than one interval was saved while the clock was wrong.
    longest = timedelta(minutes=_INTERVALS.get(choices.check_schedule, 25 * 60))
    return now < due <= now + longest


def _in_parts[T](
    service: AutomationService,
    permit: WriterPermit,
    items: Sequence[T],
    work: Callable[[InboxRepository, Session, Sequence[T]], None],
) -> None:
    """Short transactions, so that the window and the other jobs get their turn."""

    for part in batched(items, _AT_ONCE):
        with service.session_factory.begin() as session:
            if not permit.holds_in(session):
                raise Stop("not_writer")
            work(InboxRepository(session), session, part)


def _as_it_lies(song: ArrivedSong) -> ArrivedSong:
    """The song with the size and time of its file now. BeatNeat changed it itself."""

    try:
        info = song.path.stat()
    except OSError:
        return song
    return replace(song, size_bytes=info.st_size, modified_time_ns=info.st_mtime_ns)


def _gone(path: Path) -> bool:
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _land(
    service: AutomationService,
    folder: InboxFolder,
    permit: WriterPermit,
    now: datetime,
) -> Arrivals:
    """Look at the folder and save what lies there. An OSError says that it can't be read."""

    path = folder.path
    with service.session_factory() as session:
        inner = inner_folders(path, session)
        seen = {row.path: row for row in _open(session, path)}
    found = arrivals(path, folder.choices, now, inner=inner, seen=seen)
    here = [song for album in found.ready for song in album.songs]
    here += [*found.waiting, *found.left]

    def land(repo: InboxRepository, _: Session, part: Sequence[ArrivedSong]) -> None:
        repo.add(part)

    _in_parts(service, permit, here, land)

    present = {song.path for song in here}
    reasons = {song.path: song.reason for song in found.waiting}
    with service.session_factory() as session:
        rows = _open(session, path, "arriving", "working", "waits", "left")
        missing = [row for row in rows if row.path not in present]
        saved = _documents(session, [_key("song", row.path, row.run_id) for row in missing])
    gone = []
    for row in missing:
        track = Track.read(saved.get(_key("song", row.path, row.run_id), {}))
        # The list keeps a song that BeatNeat changed or moved.
        if (track is None or not track.changed_files()) and _gone(row.path):
            gone.append(row)
    if not path.is_dir():
        raise OSError

    def forget(repo: InboxRepository, session: Session, part: Sequence[ArrivedSong]) -> None:
        repo.forget(part)
        _drop(session, [_key("song", row.path, row.run_id) for row in part if row.run_id])

    def explain(repo: InboxRepository, session: Session, part: Sequence[ArrivedSong]) -> None:
        for row in part:
            repo.move_on(
                row, row.step, "arriving", reasons[row.path], row.run_id, now=row.changed_at
            )

    _in_parts(service, permit, gone, forget)
    _in_parts(
        service,
        permit,
        [
            row
            for row in rows
            if row.state == "arriving" and reasons.get(row.path, row.reason) != row.reason
        ],
        explain,
    )
    return found


def _drop(session: Session, keys: Sequence[str]) -> None:
    for part in batched(keys, 500):
        session.execute(delete(AppSettingModel).where(AppSettingModel.key.in_(part)))


def _answers(service: AutomationService, paths: Sequence[Path]) -> dict[Path, str]:
    """What Review says now about songs that wait for a decision there."""

    from beatneat.db.models import InventoryRecordModel as Record

    names = {normalize_path(path): path for path in paths}
    found: dict[Path, str] = {}
    with service.session_factory() as session:
        for part in batched(names, 500):
            rows = session.execute(
                select(Record.normalized_path, Record.review_state).where(
                    Record.normalized_path.in_(part)
                )
            )
            found.update((names[key], str(state)) for key, state in rows)
    return found


def _valid(track: Track, row: ArrivedSong, folder: InboxFolder) -> bool:
    """A saved line is never trusted with another place than its own."""

    source, choices = row.path, folder.choices
    return (
        track.original == str(source)
        and track.run_id == row.run_id
        and source.is_relative_to(folder.path)
        and ".." not in source.parts
        and (
            track.path == source
            or bool(
                "file" in track.done
                and choices.destination
                and track.path.is_relative_to(choices.destination)
                and ".." not in track.path.parts
            )
        )
    )


def _folder(
    service: AutomationService,
    folder: InboxFolder,
    permit: WriterPermit,
    now: datetime,
    transport: str,
    checkpoint: Checkpoint | None,
) -> Doc:
    path, choices = folder.path, folder.choices
    state = _clock(service, path)
    if state.get("paused"):
        return {"reason": "person"}
    if state.get("reason") in _STOPPED:
        return {"reason": state["reason"]}
    if transport == "schedule" and choices.check_schedule == "off":
        return {"reason": "off"}
    if transport == "schedule" and not state.get("again"):
        if choices.check_schedule == "at_start":
            if path in _STARTS.setdefault(service, set()):
                return {"reason": "early"}
        elif _early(state, choices, now):
            return {"reason": "early"}
    if choices.pause_full_screen and app_fills_screen():
        _clock(service, path, reason="screen", again=True)
        return {"reason": "screen"}
    _STARTS.setdefault(service, set()).add(path)
    next_time = next_check(choices, now)
    _clock(
        service,
        path,
        last=now.isoformat(),
        next=next_time.isoformat() if next_time else None,
        reason="",
        again=True,
    )
    try:
        found = _land(service, folder, permit, now)
    except InterruptedError:
        raise
    except OSError:
        _clock(service, path, reason="away", again=False)
        return {"reason": "away"}

    order, names = steps(), step_names()
    grant = InboxRules(service.session_factory).grant(path)
    with service.session_factory() as session:
        rules = rules_now(path, session)
        allowed = (
            folder.permission == "given"
            and grant is not None
            and grant.folder == path
            and grant.choices == choices
            and choices.mode != "prepare_only"
            and holds(grant, session)
        )
        repo = InboxRepository(session)
        busy = _too_many(session, folder)
        # Also a step of a song that is done: a newer BeatNeat was here.
        done = {step for step, _ in repo.counts(path)}
        rows = sorted(_open(session, path), key=lambda row: row.id)  # who came first, goes first
        saved = _documents(
            session, [_key("song", row.path, row.run_id) for row in rows if row.run_id]
        )
    tracks = {
        row.id: Track.read(saved.get(_key("song", row.path, row.run_id), {}))
        for row in rows
        if row.run_id
    }
    only = missing_choice(choices)
    if only:
        grant = None
    elif grant is None or not allowed:
        grant, only = None, "prepared"
    elif not service._settings().online_lookup_enabled:
        only = "offline"
    elif _library_away(service, choices):
        only = "away"
    elif busy or any(
        row.reason == "daily_limit" and (track := tracks.get(row.id)) and track.grant_id == grant.id
        for row in rows
    ):
        only = "daily_limit"
    if (
        names != tuple(step.name for step in order)
        or done - set(names)
        or any(
            track and {*track.done, *([track.pending] if track.pending else [])} - {*names, "undo"}
            for track in tracks.values()
        )
        or any(
            track is None and _key("song", row.path, row.run_id) in saved
            for row in rows
            if row.run_id
            for track in (tracks[row.id],)
        )
    ):
        only = "unknown"
    asked = [row for row in rows if row.state == "waits" and row.reason in _ASKS_REVIEW]
    answers = _answers(service, [row.path for row in asked])
    decided = {
        row.id
        for row in asked
        if (track := tracks.get(row.id)) and answers.get(row.path, track.answer) != track.answer
    }
    albums = {row.path.parent for row in asked if row.id in decided and row.reason == "album"}
    ready = {song.path for album in found.ready for song in album.songs}
    groups: dict[tuple[str, Path], list[Track]] = defaultdict(list)
    waits: list[tuple[ArrivedSong, str]] = []
    old: list[str] = []
    for row in rows:
        track = tracks.get(row.id)
        if row.state == "waits" and not (
            row.reason in _RETRY
            or (row.reason == "away" and track and track.pending)
            or (
                transport == "manual"
                and row.reason == "copy"
                and track
                and track.question in {"same_delivery", "copy_check"}
            )
            or (row.reason in _NOT_ALLOWED and not only)
            or row.id in decided
            or (
                row.reason in _BY_RULES
                and only in {"", *_CHOICES}
                and track
                and track.rules != rules
            )
            # An answer counts for the permission of now, so the question is asked under it.
            or (
                row.reason == "copy" and grant and not only and track and track.grant_id != grant.id
            )
            or (row.reason == "album" and row.path.parent in albums)
        ):
            continue
        if track is not None and track.pending == "undo":
            if row.state == "working":  # a stop cut the Undo off, and only the person goes on
                waits.append((_as_it_lies(row), "undo"))
            continue
        moved = track is not None and "file" in track.done
        if not moved and row.path not in ready and not (track and track.pending):
            continue
        if track is not None:
            if not _valid(track, row, folder):
                waits.append((row, "changed"))
                continue
            track.order, track.line = list(names), row.id
            if track.reason == "album_wait":
                # No writes yet. Include the rest of this delivery in the same run.
                old.append(track.key)
                track.run_id = ""
            if "write" not in track.done and (
                track.reason or (grant and track.grant_id != grant.id) or track.rules != rules
            ):
                refresh_sound = track.question == "copy_check"
                track.plan_again()
                if refresh_sound or track.reason == "source_retry":
                    track.done.pop("read", None)
            track.reason, track.state = "", "working"
        elif row.run_id:
            waits.append((row, "interrupted" if only != "unknown" else "unknown"))
            continue
        else:
            track = Track(str(row.path), "", list(names), str(row.path), line=row.id)
        track.rules = rules
        track.grant_id = grant.id if grant else track.grant_id
        groups[(track.run_id, row.path.parent)].append(track)

    def hold(repo: InboxRepository, _: Session, part: Sequence[tuple[ArrivedSong, str]]) -> None:
        for row, reason in part:
            repo.move_on(row, row.step, "waits", reason, row.run_id)

    _in_parts(service, permit, waits, hold)
    size = min(250, max(1, choices.run_songs))
    count = 0
    waiting = {album.folder: album.last_change_ns for album in found.ready}
    table = {step.name: step for step in order}
    recordings: dict[int, str] = {}
    total = sum(map(len, groups.values()))
    report = _meter(path, total, checkpoint)
    with _LOCK:
        _LIVE[path] = {
            "done": 0,
            "total": total,
            "seconds_left": None,
            "filed": 0,
            "waits": 0,
            "removed": 0,
        }

    def advance(done: int, size: int, name: str) -> None:
        report(count + done, size, name)

    for run_id in dict.fromkeys(key[0] for key in groups):
        together = [
            part
            for (run, parent), group in groups.items()
            if run == run_id
            # Songs beside each other in the Inbox folder itself are no album.
            for part in (batched(group, size) if parent == path else (group,))
        ]
        for batch in batches(together, size):
            identifier = run_id or str(uuid4())
            for track in batch:
                track.run_id = identifier
            ctx = Context(
                service,
                folder,
                grant,
                permit,
                now,
                batch,
                advance,
                total=len(batch),
                changed=waiting,
                recordings=recordings,
                rules=rules,
            )
            if len(batch) > max(size, _LARGEST):
                ctx.wait("large")
                continue
            for track in batch:
                _ready(replace(ctx, tracks=[track]), table, only)
            ctx.save()
            _run(ctx, order, only)
            count += len(batch)

    _in_parts(service, permit, old, lambda _, session, part: _drop(session, part))
    _clock(service, path, reason=only, again=False, seconds_left=0)
    return {"count": count, "reason": only}


def _library_away(service: AutomationService, choices: InboxChoices) -> bool:
    """Whether finished songs have nowhere to go now. Their drive may come back by itself."""

    place = choices.destination if choices.move else None
    if place is None or not place.is_dir():
        return place is not None
    with service.session_factory() as session:
        return emptied(session, place)


def _undo_places(track: Track) -> set[Path]:
    """The folders that Undo of a song needs: where it is now, and where it came from."""

    return {track.path.parent, Path(track.original).parent}


def _goes_on(context: Context, step: Step) -> bool:
    """A song whose library copy has gone for it gets the name as soon as that can be, or the copy
    comes back. No new start is needed, and until then the person reads where both are."""

    song = context.song
    if step.name != "file" or not song.intent.startswith("same:"):
        return False
    place = _copies(context.service).go_on(song.intent)
    if place is not None:
        song.copy_choice["blocked_path"] = str(place)
        return False
    return _settled(context, step)


def _ready(context: Context, table: Mapping[str, Step], only: str) -> None:
    """Settle what a stop left open, and see that the song is still the one that was read."""

    track = context.song
    if track.pending:
        step = table.get(track.pending)
        if step is None or not (_settled(context, step) or _goes_on(context, step)):
            context.wait(_unclear(track, away=only == "away"))
            return
    if only in _CHOICES:
        context.wait(only)
        return
    if only and track.changed_files():
        context.wait("permission" if only == "prepared" else only)
        return
    if track.done.get("file", {}).get("copy") == "leave":
        track.state = "removed_as_copy"
        return
    if "file" in track.done and not _gone(track.path):
        return  # Only servers and playlists follow. They need the place, not the same bytes.
    if track.copy_choice.get("answered") and "compare" in track.done and "file" not in track.done:
        from beatneat.automation.inbox_answer import can_continue

        if not can_continue(context):
            track.copy_choice = {}
            track.done.pop("compare", None)
            context.wait("copy")
        return
    if "compare" in track.done and "file" not in track.done:
        # What happens to a library copy is decided under the choices and the library of now.
        if track.changed_files():
            track.done.pop("compare")
            track.copy_choice = {}
        else:
            track.plan_again()
    try:
        info = track.path.stat()
        if track.digest and (info.st_size, info.st_mtime_ns) == (track.size, track.modified):
            return  # Each write reads the bytes again.
        identity = capture_source_identity(track.path)
    except (OSError, ValueError, RuntimeError):
        context.wait("changed")
        return
    if track.digest and track.digest != identity.sha256_hex:
        context.wait("changed")
        return
    track.seen(identity)


@dataclass(frozen=True)
class FilingPreview:
    """A one-use desktop offer, never deserialized from a request or a history entry."""

    folder: Path
    rules: str
    grant_id: int
    items: tuple[Doc, ...]
    playlists: tuple[tuple[str, str], ...]
    snapshot: str
    expires: float = field(default_factory=lambda: monotonic() + 600, compare=False)
    consumed: Lock = field(default_factory=Lock, compare=False)


def _filing(
    service: AutomationService, path: Path, permit: WriterPermit
) -> tuple[FilingPreview, Context]:
    rules = InboxRules(service.session_factory)
    folder = next((f for f in rules.folders() if f.path == path), None)
    grant = rules.grant(path)
    state = _clock(service, path)
    if folder and (missing := missing_choice(folder.choices)):
        raise Stop(missing)
    if (
        not folder
        or folder.permission != "given"
        or not grant
        or grant.folder != path
        or grant.choices != folder.choices
        or folder.choices.mode == "prepare_only"
        or state.get("paused")
        or state.get("reason") != "daily_limit"
        or not service._settings().online_lookup_enabled
    ):
        raise Stop("permission")
    with service.session_factory() as session:
        mark = rules_now(path, session)
        if not holds(grant, session):
            raise Stop("permission")
        rows = sorted(
            (r for r in _open(session, path, "waits") if r.reason == "daily_limit"),
            key=lambda r: r.id,
        )
        docs = _documents(session, [_key("song", row.path, row.run_id) for row in rows])
    if not rows or len(docs) != len(rows):
        raise Stop("changed")
    tracks = []
    for row in rows:
        track = Track.read(docs.get(_key("song", row.path, row.run_id), {}))
        if (
            not track
            or not _valid(track, row, folder)
            or track.line != row.id
            or track.grant_id != grant.id
            or track.rules != mark
            or track.reason != "daily_limit"
            or track.changed_files()
            or set(track.done) != {"read", "name", "compare"}
            or track.order != list(step_names())
            or not _as_left(track)
        ):
            raise Stop("changed")
        tracks.append(track)
    ctx = Context(
        service, folder, grant, permit, datetime.now(UTC), tracks, total=len(tracks), rules=mark
    )
    if why := ctx.halted():
        raise Stop(why)
    albums = _known(service, ctx.paths)
    if ctx.choices.copies in {"better", "new"}:
        _album_scope(ctx)
    answers = _answers(service, ctx.paths)
    items = []
    for track in tracks:
        if answers.get(track.path, "") != track.answer:
            raise Stop("changed")
        one = replace(ctx, tracks=[track])
        # A newly protected copy or a new library match invalidates this offer.
        original = track.copy_choice
        # Re-evaluate copy protection without merging fields into the saved plan twice.
        fresh = replace(track, copy_choice={}, fields=dict(track.fields))
        _compare(replace(one, tracks=[fresh]))
        if original != fresh.copy_choice:
            raise Stop("copy")
        plan = _file(one)
        leaving = track.copy_choice.get("result")
        target = str(plan.members[0].target_path) if plan and leaving != "leave" else track.original
        removed = (
            track.original
            if leaving == "leave"
            else original.get("library_path", "")
            if leaving == "replace"
            else ""
        )
        album = albums.get(normalize_path(track.path), (0, ""))[1]
        items.append(
            {
                "path": track.original,
                "album": album or (track.path.parent.name if track.path.parent != path else ""),
                "target": target if leaving != "leave" else "",
                "removed": removed,
            }
        )
        track.intent = ""
    lists = []
    if ctx.choices.playlist or ctx.choices.playlist_ids:
        with service.session_factory() as session:
            for program in ctx.choices.playlist_programs:
                saved = _load(session, _target_key(ctx, program))
                chosen = dict(ctx.choices.playlist_ids).get(program) or saved.get("playlist_id")
                if not chosen and saved.get("addition_id"):
                    raise Stop("playlist")
                name = ctx.choices.playlist or ""
                detail = " · ".join(
                    filter(
                        None,
                        [
                            name,
                            str(chosen or ""),
                            str(ctx.choices.playlist_folder or "")
                            if program == "playlist_file"
                            else "",
                        ],
                    )
                )
                lists.append((program, detail))
    return FilingPreview(path, mark, grant.id, tuple(items), tuple(lists), _key("offer", docs)), ctx


def filing_preview(service: AutomationService, path: Path) -> FilingPreview | None:
    if path in _BUSY or not may_write(service) or not (permit := WriterPermit.admit(service)):
        return None
    try:
        return _filing(service, path, permit)[0]
    except (Wait, ValueError, RuntimeError, OSError):
        return None


def file_confirmed(service: AutomationService, preview: FilingPreview) -> Doc:
    """Rebuild the offer before admission. Never resume the folder or renew its grant."""
    path = preview.folder
    if monotonic() > preview.expires or not preview.consumed.acquire(blocking=False):
        return {"status": "stale"}
    if not may_write(service) or not (permit := WriterPermit.admit(service)):
        return {"status": "not_writer"}
    with service.operation_runs.fenced(permit):
        with _LOCK:
            if path in _BUSY:
                return {"status": "busy"}
            _BUSY.add(path)
        try:
            current, ctx = _filing(service, path, permit)
            if current != preview or monotonic() > preview.expires:
                return {"status": "stale"}
            identifier = str(uuid4())
            old = [t.key for t in ctx.tracks]
            for t, item in zip(ctx.tracks, current.items, strict=True):
                t.run_id, t.state, t.reason = identifier, "working", ""
                ctx.confirmed[(identifier, t.line, t.original)] = item["target"]
            ctx.check(songs=False)
            ctx.checkpoint = _meter(path, len(ctx.tracks), None)
            ctx.save()
            _in_parts(service, permit, old, lambda _, session, part: _drop(session, part))
            try:
                _run(ctx, steps(), "")
            except Stop as stop:
                if stop.reason != "not_writer":
                    _clock(service, path, reason=stop.reason, again=stop.reason in _GOES_ON)
                return {
                    "status": "incomplete",
                    "run_id": identifier,
                    "message": _message(stop.reason),
                }
            _clock(service, path, reason="", again=False, seconds_left=0)
            return {"status": "checked", "run_id": identifier}
        except (Wait, ValueError, RuntimeError, OSError):
            return {"status": "stale"}
        finally:
            with _LOCK:
                _LIVE.pop(path, None)
                _BUSY.remove(path)


def due(service: AutomationService, now: datetime) -> bool:
    """Only submit an operation run when at least one clock needs a look."""
    for folder in InboxRules(service.session_factory).folders():
        state = _clock(service, folder.path)
        if state.get("paused") or state.get("reason") in _STOPPED:
            continue
        schedule = folder.choices.check_schedule
        if schedule == "off":
            continue
        if state.get("again"):
            return True
        if schedule == "at_start":
            if folder.path not in _STARTS.get(service, set()):
                return True
        elif not _early(state, folder.choices, now):
            return True
    return False


def tick(
    service: AutomationService,
    *,
    transport: str = "schedule",
    now: datetime | None = None,
    folder: Path | None = None,
    checkpoint: Checkpoint | None = None,
) -> Doc:
    """One look at the Inbox folders that are due. Call it from a worker, never from the window."""

    if not may_write(service) or not (permit := WriterPermit.admit(service)):
        return {"status": "not_writer"}
    now = now or datetime.now(UTC)
    results = []
    with service.operation_runs.fenced(permit):
        with _LOCK:
            if getattr(service, "_inbox_recovered", None) is False:
                if _BUSY:
                    return {"status": "busy", "folders": []}
                _copies(service).recover()
                service._inbox_recovered = True
        for saved in InboxRules(service.session_factory).folders():
            if folder is not None and saved.path != folder:
                continue
            with _LOCK:
                if saved.path in _BUSY:
                    results.append({"folder": str(saved.path), "reason": "busy"})
                    continue
                _BUSY.add(saved.path)
            try:
                results.append(
                    {
                        "folder": str(saved.path),
                        **_folder(service, saved, permit, now, transport, checkpoint),
                    }
                )
            except Stop as stop:
                if stop.reason == "not_writer":
                    return {"status": "not_writer"}
                _clock(
                    service,
                    saved.path,
                    reason="" if stop.reason == "again" else stop.reason,
                    again=stop.reason in _GOES_ON,
                )
                results.append({"folder": str(saved.path), "reason": stop.reason})
            except InterruptedError:
                raise
            except Exception as error:
                # One folder in trouble stops no other. The next check tries it again.
                diagnostic_event("inbox_folder_failed", error=type(error).__name__)
                _clock(service, saved.path, reason="failed", again=False)
                results.append({"folder": str(saved.path), "reason": "failed"})
            finally:
                with _LOCK:
                    _LIVE.pop(saved.path, None)
                    _BUSY.remove(saved.path)
    if folder is not None and not results:
        return {"status": "unknown", "folders": []}
    incomplete = any(row.get("reason") in _INCOMPLETE for row in results)
    return {"status": "incomplete" if incomplete else "checked", "folders": results}


def answered(
    service: AutomationService, songs: Sequence[ArrivedSong], *, now: datetime | None = None
) -> None:
    """An answer reopens a question. It cannot approve a change or a pending write.

    It goes on with the songs, so call it from a worker, never from the window.
    """

    if not may_write(service) or not (permit := WriterPermit.admit(service)):
        return
    for folder in dict.fromkeys(song.folder for song in songs):
        wanted = {song.path for song in songs if song.folder == folder}
        with service.session_factory() as session:
            rows = [row for row in _open(session, folder, "waits") if row.path in wanted]
            saved = _documents(session, [_key("song", row.path, row.run_id) for row in rows])

        def reopen(
            repo: InboxRepository,
            session: Session,
            part: Sequence[ArrivedSong],
            saved: Mapping[str, Doc] = saved,
        ) -> None:
            for row in part:
                key = _key("song", row.path, row.run_id)
                track = Track.read(saved.get(key, {}))
                if track is None:  # what was saved about it is gone, so it starts again
                    repo.move_on(row, "landed", "arriving")
                    continue
                if track.pending == "undo":
                    continue
                if not track.pending and "write" not in track.done:
                    track.plan_again()
                    if row.reason in {"source", "failed", "damaged"}:
                        track.done.pop("read", None)
                track.waits = {}
                track.reason = ""
                _save(session, key, asdict(track))
                repo.move_on(row, row.step, "working", "", row.run_id)

        _in_parts(service, permit, rows, reopen)
        _clock(service, folder, again=True)
        tick(service, transport="answer", now=now, folder=folder)


def _message(reason: str) -> str:
    return words.REASONS[reason]() if reason in words.REASONS else ""


def status(service: AutomationService) -> Doc:
    folders = []
    for folder in InboxRules(service.session_factory).folders():
        with service.session_factory() as session:
            state = _load(session, _key("clock", folder.path))
            repository = InboxRepository(session)
            found = repository.counts(folder.path)
            filed_today = repository.filed_today(folder.path)
            copies_waiting = repository.copy_count(folder.path)
            held = state.get("reason") == "daily_limit" and any(
                row.reason == "daily_limit" for row in _open(session, folder.path, "waits")
            )
        counts: Counter[str] = Counter()
        states: Counter[str] = Counter()
        for (step, where), songs in found.items():
            counts[step] += songs
            states[where] += songs
        reason = "person" if state.get("paused") else state.get("reason", "")
        live = _LIVE.get(folder.path)
        folders.append(
            {
                "folder": str(folder.path),
                "paused": bool(state.get("paused")),
                "running": folder.path in _BUSY,
                "counts": dict(counts),
                "states": dict(states),
                "filed_today": filed_today,
                "copies_waiting": copies_waiting,
                "last": state.get("last"),
                "next": state.get("next"),
                "reason": reason,
                "message": _message(reason),
                "seconds_left": live.get("seconds_left") if live else None,
                "progress": live,
                "can_file": bool(
                    reason == "daily_limit"
                    and held
                    and folder.permission == "given"
                    and folder.path not in _BUSY
                ),
            }
        )
    return {"folders": folders}


def album_message(reason: str, album: str) -> str:
    if reason == "library_short":
        return words.ANSWER_LIBRARY_SHORT(album=album)
    return words.COPY_QUESTIONS.get(reason, words.ANSWER_ALBUM_UNCERTAIN)()


def _details(row: ArrivedSong, track: Track | None) -> Doc:
    data: Doc = {"message": _message(row.reason)}
    if not track or track.original != str(row.path) or track.run_id != row.run_id:
        return data
    for key in ("title", "artist", "album", "album_artist", "untagged"):
        if key in track.tags_read:
            data[key] = track.tags_read[key]
    if row.state == "waits" and row.reason == track.reason:
        if row.reason == "copy_recovery":
            data["message"] = words.INBOX_RUN_COPY_RECOVERY(
                song=track.copy_choice["blocked_path"], copy=track.copy_choice["library_path"]
            )
        questions = {"review": words.REVIEW_QUESTIONS, "copy": words.COPY_QUESTIONS}
        if message := questions.get(row.reason, {}).get(track.question):
            data.update(question=track.question, message=message())
        if row.reason == "copy" and track.compare_path:
            data.update(answer="compare", compare_path=track.compare_path)
            if len(track.compare_paths) > 1:
                data["copies"] = track.compare_paths
            elif track.album_limits:
                limits = {
                    key: album_message(reason, track.library_album)
                    for key, reason in track.album_limits.items()
                    if key in {"old", "new"}
                }
                data["album_limits"] = limits
                if limits and track.question in {
                    "better",
                    "old_better",
                    "equal",
                    "unclear",
                    "other_album",
                    "other_song",
                }:
                    data["message"] = limits.get("new") or limits.get("old")
        elif row.reason in _ASKS_REVIEW:
            data["answer"] = "name" if track.question == "no_match" else "choose"
    if row.state in {"working", "waits"} and track.done.get("file") and track.path != row.path:
        data["current_path"] = str(track.path)
    return data


def _history(session: Session, rows: Sequence[ArrivedSong]) -> Doc:
    saved = _documents(session, [_key("song", r.path, r.run_id) for r in rows])
    songs = []
    for row in rows:
        track = Track.read(saved.get(_key("song", row.path, row.run_id), {}))
        undo = False
        shared = False
        moved = bool(track and track.made_at)
        if track and row.state != "undone" and track.pending in {"", "undo"} and not moved:
            undo = bool(
                track.additions()
                or track.pending == "undo"
                or any(value for key, value in track.done.items() if key != "tell")
            )
            shared = track.shared_playlist or track.done.get("playlist", {}).get("shared", 1) > 1
        songs.append(
            {
                "path": str(row.path),
                "library_path": str(row.library_path) if row.library_path else None,
                "state": row.state,
                **_details(row, track),
                "undo": undo,
                "undo_moved": moved and row.state != "undone",
                "shared": shared,
            }
        )
    latest = max((r.changed_at for r in rows if r.changed_at), default=None)
    return {
        "run_id": rows[0].run_id,
        "folder": str(rows[0].folder),
        "when": latest.isoformat() if latest else None,
        "states": dict(Counter(r.state for r in rows)),
        "songs": songs,
        "running": rows[0].folder in _BUSY,
    }


def arrivals_list(
    service: AutomationService,
    folder: Path | None = None,
    *,
    state: ArrivalState | None = None,
    limit: int = 100,
    offset: int = 0,
    by_run: bool = False,
) -> Doc:
    with service.session_factory() as session:
        if by_run:
            if state is not None:
                raise ValueError("Choose whole runs or one song state.")
            repo = InboxRepository(session)
            ids, total = repo.runs(folder, limit=min(12, max(1, limit)), offset=max(0, offset))
            return {
                "total": total,
                "items": [_history(session, batch) for key in ids if (batch := repo.of_run(key))],
            }
        repo = InboxRepository(session)
        rows, total = repo.page(folder, state, limit=min(100, max(limit, 1)), offset=max(0, offset))
        saved = _documents(session, [_key("song", r.path, r.run_id) for r in rows if r.run_id])
        details = {
            r.id: _details(r, Track.read(saved.get(_key("song", r.path, r.run_id), {})))
            for r in rows
        }
        # Count the whole delivery for a waiting track even across the page boundary.
        waiting = {
            r.run_id for r in rows if r.run_id and r.state == "waits" and details[r.id].get("album")
        }
        for key in waiting:
            members = repo.of_run(key)
            extra = _documents(
                session,
                [
                    _key("song", r.path, key)
                    for r in members
                    if _key("song", r.path, key) not in saved
                ],
            )
            totals: dict[tuple[Path, str, str], Counter[str]] = defaultdict(Counter)
            for member in members:
                data = details.get(member.id)
                if data is None:
                    data = _details(
                        member, Track.read(extra.get(_key("song", member.path, key), {}))
                    )
                totals[_album_key(member, data)][member.state] += 1
            for row in rows:
                if row.run_id == key and details[row.id].get("album"):
                    counts = totals[_album_key(row, details[row.id])]
                    details[row.id].update(album_total=counts.total(), album_filed=counts["filed"])
    answers = _answers(
        service, [r.path for r in rows if r.state == "waits" and r.reason in _ASKS_REVIEW]
    )
    return {
        "total": total,
        "items": [
            asdict(row)
            | {
                "path": str(row.path),
                "folder": str(row.folder),
                **details[row.id],
                "review_state": answers.get(row.path),
                "library_path": str(row.library_path) if row.library_path else None,
                "landed_at": row.landed_at.isoformat() if row.landed_at else None,
                "changed_at": row.changed_at.isoformat() if row.changed_at else None,
            }
            for row in rows
        ],
    }


def _album_key(row: ArrivedSong, data: Doc) -> tuple[Path, str, str]:
    return (
        row.path.parent,
        data.get("album", ""),
        data.get("album_artist") or data.get("artist", ""),
    )


def _taken_out(service: AutomationService, addition: str) -> bool:
    """Whether an earlier Undo, cut off later on, already took these songs out of the playlist."""

    from sqlalchemy.exc import NoResultFound

    from beatneat.db.playlist_additions import Additions

    history = Additions(service.session_factory)
    try:
        history.load(addition)
    except NoResultFound:
        return False
    if any(outcome == "undone" for _, _, outcome in history.undos(addition)):
        return True
    return history.added(addition) is None and not any(
        history.load(open_one).get("undo_of") == addition for open_one in history.pending()
    )


def _undo_open(service: AutomationService, addition: str) -> bool:
    """Whether an Undo of this addition began and nobody knows yet what came of it."""

    from beatneat.db.playlist_additions import Additions

    history = Additions(service.session_factory)
    return any(history.load(one).get("undo_of") == addition for one in history.pending())


def _as_left(track: Track) -> bool:
    """Whether the file is still as BeatNeat left it. After a stop inside Undo, each Undo asks."""

    if track.pending == "undo":
        return True
    if track.done.get("file", {}).get("copy") == "leave":
        return _gone(track.path)
    try:
        return capture_source_identity(track.path).sha256_hex == track.digest
    except (OSError, ValueError, RuntimeError):
        return False


def _not_undone(track: Track, reason: str) -> Doc:
    return {"path": track.current, "reason": reason, "message": _message(reason)}


def _holding_cover(
    service: AutomationService, going: Sequence[Track], staying: Iterable[Path]
) -> list[Doc]:
    """The songs that would take the cover of their album from a song that stays in the library.
    One that isn't there any more needs no cover."""

    from beatneat.application.folder_rest_plan import album_folder

    albums = {album_folder(path) for path in staying if not _gone(path)}
    held = []
    for track in going:
        if album_folder(track.path) not in albums or not (move := track.done.get("file")):
            continue
        try:
            plan = _move(service).receipt(move["operation_id"]).plan
        except (ValueError, OSError, RuntimeError, KeyError):
            continue  # its own Undo says so
        if any(item.shared_folder and not item.copy for item in plan.companion_moves):
            held.append(
                _not_undone(track, "whole_album") | {"message": words.INBOX_RUN_WHOLE_ALBUM()}
            )
    return held


def undo_preview(service: AutomationService, *, run_id: str, song: Path | None = None) -> Doc:
    """What Undo of a run, or of one song of it, takes back. ``left``: songs that stay as they are
    because they were changed since. They hold nobody else."""

    selection: list[Doc] = []
    left: list[Doc] = []
    checks: dict[str, str] = {}
    note: Doc = {}
    with service.session_factory() as session:
        arrivals = [r for r in InboxRepository(session).of_run(run_id) if r.state != "undone"]
        rows = [row for row in arrivals if song is None or row.path == song]
        saved = _documents(session, [_key("song", row.path, run_id) for row in rows])
        taken = InboxRepository(session).taken(rows)
    known = set(step_names())
    tracks = [Track.read(saved.get(_key("song", row.path, run_id), {})) for row in rows]
    unreachable = out_of_reach(
        service.session_factory,
        (place for track in tracks if track is not None for place in _undo_places(track)),
    )
    for row, track in zip(rows, tracks, strict=True):
        data = saved.get(_key("song", row.path, run_id), {})
        if track is None or set(track.done) - known:
            return {"status": "blocked", "message": _message("unknown")}
        additions = track.additions()
        if (
            not additions
            and track.pending != "undo"
            and not any(value for key, value in track.done.items() if key != "tell")
        ):
            continue
        if track.pending not in {"", "undo"}:
            left.append(_not_undone(track, _unclear(track)))
        elif not track.made_at and unreachable & _undo_places(track):
            left.append(_not_undone(track, "away"))
        elif row.path in taken or not _as_left(track):
            left.append(_not_undone(track, "changed"))
        elif track.made_at:
            left.append(_not_undone(track, "moved"))
        elif song and (
            track.shared_playlist or track.done.get("playlist", {}).get("shared", 1) > 1
        ):
            # One addition put all songs of the run into the playlist, and only all come out.
            return {"status": "blocked", "message": _message("together")}
        else:
            selection.append({"folder": str(row.folder), "track": data, "additions": additions})
    staying = [Path(item["path"]) for item in left]
    if song:
        staying += [r.library_path for r in arrivals if r.path != song and r.library_path]
    held = _holding_cover(service, [Track(**entry["track"]) for entry in selection], staying)
    left += held
    kept = {item["path"] for item in held}
    selection = [entry for entry in selection if entry["track"]["current"] not in kept]
    if not selection:
        return {"status": "changed" if left else "empty", "left": left}
    from beatneat.application.playlist_additions import inbox_undo
    from beatneat.automation.inbox_playlists import departing, playlist_warnings

    readings = []
    away: set[str] = set()
    for addition in dict.fromkeys(a for entry in selection for a in entry["additions"]):
        if _taken_out(service, addition):
            continue
        with inbox_undo(kept) as reading:
            preview = service.invoke(_ADD + "undo.preview", {"addition_id": addition})
        if reading.plan:
            readings.append(reading)
        if preview.get("moved_paths"):
            note.setdefault("playlist_left", []).extend(preview["moved_paths"])
            note["message"] = _message("playlist_stays")
        if preview["status"] == "ready":
            checks[addition] = preview["confirmation_id"]
        elif preview["status"] in {"unchanged", "undone"}:
            if preview.get("gone_paths"):
                note["message"] = _message("playlist_stays")
        elif preview["status"] in {"unavailable", "missing_key"} and not _undo_open(
            service, addition
        ):
            from beatneat.db.playlist_additions import Additions

            # No removal authority for this server. Never bypass a pending Undo or a
            # refused file transaction, or retry a removal after the person confirms.
            program = Additions(service.session_factory).load(addition)["request"]["program"]
            if program not in {"plex", "emby", "jellyfin", "jriver"}:
                return {"status": "blocked", "message": _message("playlist"), "left": left}
            away.add(program)
        elif preview["status"] == "changed" and not _undo_open(service, addition):
            # The person or a later run changed that playlist. It stays as it is, and holds no song.
            note["message"] = _message("playlist_stays")
            note.setdefault("playlist_left", []).extend(
                entry["track"]["current"] for entry in selection if addition in entry["additions"]
            )
        else:
            return {"status": "blocked", "message": _message("playlist"), "left": left}
    songs = departing(service, [entry["track"] for entry in selection])
    if away:
        note["message"] = " ".join(
            filter(None, [note.get("message"), words.INBOX_RUN_PLAYLIST_AWAY()])
        )
    warnings = playlist_warnings(service, songs, readings, away)
    confirmation = uuid4().hex
    with service.session_factory.begin() as session:
        _save(
            session,
            _key("undo", confirmation),
            {
                "selection": selection,
                "left": left,
                "checks": checks,
                "note": note,
                "expires": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
            },
        )
    return {
        "status": "ready",
        "confirmation_id": confirmation,
        "left": left,
        **note,
        **warnings,
        "items": [
            {
                "path": entry["track"]["current"],
                "steps": (["playlist"] if entry["additions"] else [])
                + [
                    key
                    for key, value in reversed(entry["track"]["done"].items())
                    if value and key not in {"tell", "playlist"}
                ],
            }
            for entry in selection
        ],
    }


def undo_execute(service: AutomationService, *, confirmation_id: str) -> Doc:
    if not may_write(service) or not (permit := WriterPermit.admit(service)):
        return {"status": "not_writer"}
    key = _key("undo", confirmation_id)
    with service.operation_runs.fenced(permit):
        with service.session_factory() as session:
            data = _load(session, key)
            if not data or datetime.now(UTC) > datetime.fromisoformat(data["expires"]):
                return {"status": "stale"}
        folders = {Path(entry["folder"]) for entry in data["selection"]}
        with _LOCK:
            if folders & _BUSY:
                return {"status": "busy"}  # a check works on these songs just now
            _BUSY.update(folders)
        try:
            return _take_back(service, permit, key, data)
        except Stop:
            return {"status": "not_writer"}
        finally:
            with _LOCK:
                _BUSY.difference_update(folders)


def _take_back(service: AutomationService, permit: WriterPermit, key: str, data: Doc) -> Doc:
    entries = data["selection"]
    tracks = [Track(**entry["track"]) for entry in entries]
    keys = [track.key for track in tracks]
    lines = {
        track.key: ArrivedSong(
            Path(track.original),
            Path(entry["folder"]),
            track.size,
            track.modified,
            step=cast(StepName, track.step),
            run_id=track.run_id,
            id=track.line,
        )
        for track, entry in zip(tracks, entries, strict=True)
    }
    with service.session_factory() as session:
        present = _documents(session, keys)
        taken = InboxRepository(session).taken(tuple(lines.values()))
    if any(present.get(k) != entry["track"] for k, entry in zip(keys, entries, strict=True)):
        return {"status": "stale"}
    left = [
        _not_undone(track, "changed")
        for track in tracks
        if Path(track.original) in taken or not _as_left(track)
    ]
    stay = {item["path"] for item in left}
    if held := _holding_cover(
        service, [track for track in tracks if track.current not in stay], map(Path, stay)
    ):
        # Their places in a playlist were to go too, so this needs a new question.
        return {"status": "changed", "left": [*left, *held, *data["left"]]}
    left += data["left"]  # the preview named these already
    if len(stay) == len(tracks):
        return {"status": "changed", "left": left}
    going = [track for track in tracks if track.current not in stay]

    def begin(repo: InboxRepository, session: Session, part: Sequence[Track]) -> None:
        _save(session, key, {})
        for track in part:
            track.pending = "undo"
            _save(session, track.key, asdict(track))
            # On its way again, so no check takes the song that comes back for a new one.
            line = lines[track.key]
            repo.move_on(line, line.step, "working", "undo", line.run_id)

    def stays(repo: InboxRepository, _: Session, part: Sequence[Track]) -> None:
        for track in part:
            line = _as_it_lies(lines[track.key])
            repo.move_on(line, line.step, "waits", "undo", line.run_id, library_path=track.path)

    _in_parts(service, permit, going, begin)
    order = {step.name: step for step in steps()}
    if data["checks"]:
        if not permit():
            raise Stop("not_writer")
        try:
            taken_out = order["playlist"].undo(
                service, {"confirmations": list(data["checks"].values())}
            )
        except (ValueError, OSError, RuntimeError, KeyError):
            taken_out = False
        if not taken_out:
            _in_parts(service, permit, going, stays)
            return {"status": "blocked", "message": _message("playlist"), "left": left}
    done = 0
    note: Doc = dict(data.get("note", {}))
    for track in reversed(going):  # The last one took the other files of the album with it.
        line = lines[track.key]
        moved: Doc = track.done.get("file") or {}
        refused = _undo_song(service, permit, track, order)
        if lists := moved.get("playlists_left"):
            note["message"] = _message("playlist_stays")
            note["playlists_left"] = [
                *note.get("playlists_left", ()),
                *(item for item in lists if item not in note.get("playlists_left", ())),
            ]
        if refused or _gone(line.path):
            away = out_of_reach(service.session_factory, _undo_places(track))
            left.append(_not_undone(track, "away" if away else "undo"))
            _in_parts(service, permit, [track], stays)
            continue
        with service.session_factory.begin() as session:
            if not permit.holds_in(session):
                raise Stop("not_writer")
            InboxRepository(session).undone([_as_it_lies(line)])
        done += 1
    status = "undone" if not left else "partial" if done else "blocked"
    return {"status": status, "count": done, "left": left, **note}


def _undo_song(
    service: AutomationService, permit: WriterPermit, track: Track, order: Mapping[str, Step]
) -> bool:
    """Take back the steps of one song, newest first, each saved, so that a stop can go on.

    True: a step refused, and the song stays as that step left it.
    """

    for name in reversed(tuple(order)):
        receipt = track.done.get(name)
        if not receipt or name in {"tell", "playlist"}:
            continue
        if not permit():
            raise Stop("not_writer")
        try:
            undone = order[name].undo(service, receipt)
        except (ValueError, OSError, RuntimeError, KeyError) as error:
            diagnostic_event("inbox_undo_failed", step=name, error=type(error).__name__)
            undone = False
        if not undone:
            return True
        track.done.pop(name)
        track.taken_back.extend(written_operations(receipt))
        if name == "file":
            track.current = track.original
        with service.session_factory.begin() as session:
            if not permit.holds_in(session):
                raise Stop("not_writer")
            _save(session, track.key, asdict(track))
    return False
