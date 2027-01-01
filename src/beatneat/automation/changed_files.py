"""Files that changed by themselves. No scan, media write, repair or automatic start."""

from __future__ import annotations

import hashlib
import math
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from sqlalchemy.exc import OperationalError

from beatneat.application.comparison_evidence import (
    Evidence,
    agreement,
    earlier,
    journal_proves,
    manifests,
)
from beatneat.application.comparison_history import History, history
from beatneat.application.comparison_reader import (
    LEGACY_M4A_VERSION,
    Interrupted,
    Read,
    Reader,
    sound_version,
)
from beatneat.application.file_checks import check_version
from beatneat.audio import playback
from beatneat.automation import comparison_undo
from beatneat.automation.writer_permit import WriterPermit, WriterPermitRefused
from beatneat.db import comparison_decisions
from beatneat.db import file_comparisons as db
from beatneat.db.inventory_scope import SavedFolder, normalize_path
from beatneat.db.operation_run_repository import is_busy, retry_when_busy
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.write_lock_wait import WriteLockWait

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.changed_files.run"
SPEEDS: Final = {"gentle": 30_000_000, "normal": 100_000_000, "fast": 0}
NEXT_STEP: Final = "Compare with a backup copy of this file before you replace anything."
RESULTS: Final = {
    "different": "Changed by itself",
    "sound": "The sound differs",
    "conflict": "Earlier records disagree",
    "saved": "Saved since then. The sound was not compared.",
    "tags": (
        "Only the tags or the cover changed. That is normal after a save. "
        "BeatNeat can't tell a damaged tag from a changed one."
    ),
    "sound_lost": "The sound could be read before and can't be read now.",
    "sound_uncertain": "The file is smaller. BeatNeat can't separate the sound from the tags.",
    "sound_saved": "Needs a look: the sound changed with a save",
    "written": "Saved by BeatNeat",
    "missing": "File missing",
    "unreadable": "Could not read the file",
    "unstable": "Changed while this check ran",
    "audio_unknown": "Could not compare the sound",
    "uncovered": "No earlier record",
    "remembered": "Remembered for next time",
    "accepted": "New record accepted",
    "audio_same": "The sound matches",
    "same": "The file matches",
}
FINDINGS: Final = db.FINDINGS
# Saved since the record, and the sound still matches it: these can be accepted all at once.
SAVES: Final = ("tags",)
# Saved since the record, and nothing says whether the sound is whole: its earlier record has no
# sound, or one that can't be compared. Each of them is a decision of its own.
UNHEARD: Final = ("saved",)
GROUPS: Final = {
    # A song that is gone needs the first look of all.
    "needs_look": (*FINDINGS, "missing"),
    "sound_not_compared": UNHEARD,
    "saved_since": (*SAVES, "written", "accepted"),
    "unchanged": ("same", "audio_same"),
    "could_not_read": ("unreadable", "unstable", "audio_unknown"),
    "everything": tuple(RESULTS),
}
_READ_PROBLEMS: Final = frozenset({"missing", *GROUPS["could_not_read"]})
SOURCES: Final = {
    "duplicates": "Duplicates",
    "manifest": "Manifest check",
    "remembered": "This page",
    "beatneat": "BeatNeat write",
    "accepted": "Accepted save",
}
_REASONS: Final = {
    "database_busy": "The Library database is busy. Choose Continue to try again.",
    "share_unavailable": "The drive stopped answering. Reconnect it and choose Continue.",
    "session_limit": "This session reached its time limit. Choose Continue for another session.",
    "read_again": "A file check is still reading. Wait for it to finish and choose Continue.",
    "writer_unavailable": "The Library writer changed. Choose Continue when it is available.",
}
_MAX_ID: Final = 2**63 - 1
type Progress = Callable[[int, int, str], None]


GIVE_UP: Final = (
    "The earlier record is given up. BeatNeat can't tell any more "
    "whether this file was damaged before."
)


def _number(token: str) -> int:
    value = token.partition("-")[0]
    if value.isdecimal() and len(value) <= 19 and 0 < int(value) <= _MAX_ID:
        return int(value)
    raise ValueError("Select a saved comparison.")


def _selection(kind: str, cutoff: int) -> db.Selection:
    if kind in UNHEARD:
        raise ValueError(
            "The sound of these files was not compared. Review them one at a time and accept "
            "each with its own approval."
        )
    if not isinstance(kind, str) or kind not in (*SAVES, "saved_since", "everything"):
        raise ValueError("Choose a filter that includes saved files.")
    return db.Selection(kinds=SAVES, cutoff=cutoff)


def _rate(speed: str, hours: float | None) -> int:
    if not isinstance(speed, str) or speed not in SPEEDS:
        raise ValueError("Choose Gentle, Normal or As fast as possible.")
    if hours is not None and (
        type(hours) not in (int, float) or not hours > 0 or not math.isfinite(hours)
    ):
        raise ValueError("Use a positive number of hours or leave the time limit empty.")
    return SPEEDS[speed]


def check_options(values: Mapping[str, Any]) -> None:
    db.selected_paths(values.get("paths"), values.get("folder"))
    if set(values) - {
        "paths",
        "folder",
        "hours",
        "speed",
        "remember",
        "accept",
        "selected",
        "give_up",
    }:
        raise ValueError("Choose a saved folder, a speed, hours and which files to remember.")
    _rate(values.get("speed", "gentle"), values.get("hours"))
    selected = values.get("selected")
    give_up = values.get("give_up", False)
    accept = values.get("accept")
    if accept is not None and (not isinstance(accept, str) or not accept or values.get("remember")):
        raise ValueError("Accept a reviewed save or make records of files, not both.")
    if accept and accept.startswith("filter-"):
        parts = accept.split("-")
        if len(parts) == 5 and parts[2].isdecimal():
            raise ValueError(
                "This approval was prepared by an earlier version of BeatNeat. "
                "Preview again to approve these songs."
            )
    if type(give_up) is not bool or (selected is not None) != give_up:
        raise ValueError(GIVE_UP)
    if selected is not None and (
        type(selected) is not list
        or not 1 <= len(selected) <= 500
        or accept is not None
        or values.get("remember")
        or not all(isinstance(t, str) for t in selected)
        or len({_number(t) for t in selected}) != len(selected)
    ):
        raise ValueError("Choose between 1 and 500 different findings.")
    if type(values.get("remember", False)) is not bool:
        raise ValueError("Choose whether to remember these files.")


def _date(value: int | None) -> str | None:
    return datetime.fromtimestamp(value / 1e9, UTC).isoformat() if value else None


def _result(file: db.File) -> dict[str, Any]:
    row = file.saved
    record = Evidence.saved(row)
    source = record.source or ("duplicates" if record.audio else None)
    return {
        "path": str(file.path),
        "outcome": row["outcome"],
        "result": RESULTS[row["outcome"]],
        "sound_recorded": bool(record.audio),
        "last_problem": row["last_problem"],
        "source": SOURCES[source] if source else None,
        "comparison": "Whole file" if record.whole else "Sound only" if record.audio else None,
        "recorded_at": _date(record.at or record.audio_at),
        "checked_at": _date(row["checked_at_ns"]),
        "accept": agreement(file),
        "recorded_size": row["size_bytes"],
        "size": row["observed_size"],
    }


def _token(value: str) -> tuple[str, int]:
    kind, _, number = value.partition("-")
    if kind not in RESULTS or not number.isdecimal() or len(number) > 19 or int(number) > _MAX_ID:
        raise ValueError("Choose a page of saved file comparisons.")
    return kind, int(number)


class _BusySave(Exception):
    """The pending batch has already exhausted its write retries."""


class ChangedFiles:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.factory = service.session_factory

    def preview(
        self,
        *,
        folder: str | None = None,
        paths: list[str] | None = None,
        speed: str = "gentle",
        hours: float | None = None,
        use_filter: str | None = None,
    ) -> dict[str, Any]:
        rate = _rate(speed, hours)
        scope = db.Scope.read(self.factory, folder, paths)
        total, size, _ = scope.counts(self.factory)
        left_out = scope.left_out(self.factory, total)
        saved = db.stored(self.factory, scope)
        whole, audio, counts, recorded = saved.whole, saved.audio, saved.counts, saved.recorded_at
        for file in db.other_checks(self.factory, scope):
            record = earlier(file, None)
            whole += int(bool(record.whole))
            audio += int(bool(record.audio))
            recorded = max(recorded, record.at or 0, record.audio_at or 0)
        return dict(
            **(
                self._review(scope, use_filter, db.current_generation(self.factory))
                if use_filter is not None
                else {}
            ),
            folders=scope.folders,
            counts=dict(counts),
            groups={key: sum(counts[k] for k in values) for key, values in GROUPS.items()},
            folder=folder,
            total=total,
            # 0.9.10: they are in no other number. With one that could not be reached, no answer is
            # an all-clear.
            **left_out.document(),
            bytes=size,
            whole=whole,
            audio_only=audio,
            uncovered=max(0, total - whole - audio),
            recorded_at=_date(recorded),
            # When the first and the last of these files were checked, and whether the latest check
            # of every chosen folder came to its end. An answer for all of them needs both.
            checked_since=_date(saved.checked_since),
            checked_at=_date(saved.checked_at),
            check_complete=not saved.not_read_again
            and (not scope.paths or total == len(scope.paths))
            and self._complete(scope),
            latest_decision=None if scope.paths else self._latest(),
            speed=speed,
            hours=hours,
            estimated_seconds=math.ceil(size / rate) if rate else None,
            note="The check also looks for earlier records in manifest checks and Duplicates.",
            media_changed=False,
        )

    def _complete(self, scope: db.Scope) -> bool:
        """Whether the latest check of every folder in ``scope`` ended by itself. A check of one
        folder says nothing about the others, and a cancelled one says nothing at all."""

        # For selected songs, resolve each path against the latest check that included it.
        # A partial run never replaces a folder or Library check.
        waiting = (
            {normalize_path(path) for path in scope.paths}
            or {normalize_path(root.path) for root in scope.roots}
            or {""}
        )
        for folder, status, paths in db.checks(self.factory, OPERATION, named=bool(scope.paths)):
            if paths is not None:
                covers = waiting.intersection(map(normalize_path, paths))
            elif folder is None:
                covers = waiting
            elif scope.paths:
                here = SavedFolder.of(folder)
                covers = {key for key in waiting if here.holds(key)}
            else:
                covers = waiting & {normalize_path(folder)}
            if covers and status != "completed":
                return False
            waiting = waiting - covers
            if not waiting:
                break
        return True  # what no saved run is about, the date of each file's own check tells

    def _latest(self) -> dict[str, Any] | None:
        """The newest use of present files that still has an Undo."""

        newest = comparison_decisions.latest(self.factory)
        if newest is None:
            return None
        return dict(
            run_id=newest["run_id"],
            count=newest["count"],
            decided_at=_date(newest["decided_at_ns"]),
        )

    def _with_undo(self, items: list[dict[str, Any]], accepted: dict[int, int]) -> None:
        """Name the decision behind each accepted record, or say that it has no Undo."""

        made = comparison_decisions.made(self.factory, accepted)
        for item in items:
            number = item.pop("_accepted", None)
            item["undo"] = (
                None if number is None else comparison_undo.undo_note(made.get(int(number)))
            )

    def _review(self, scope: db.Scope, use_filter: str, cutoff: int) -> dict[str, Any]:
        """Bind a whole filter to the exact versions the user agrees to replace.

        Stream the agreement on ordered evidence, without materializing a
        400,000-row list of paths or accepting later additions to the filter.
        """
        selection = _selection(use_filter, cutoff)
        digest = hashlib.sha256(repr((scope.identity, use_filter, cutoff)).encode())
        count = size = last = 0
        for rows in db.pages(
            self.factory, scope, after=0, last=_MAX_ID, legacy=False, selection=selection
        ):
            for file in rows:
                if token := agreement(file):
                    digest.update((token + "\n").encode())
                    count += 1
                    last = file.id
                    size += file.size
        return dict(
            use_count=count,
            use_bytes=size,
            use_last=last,
            use_present=f"filter-{use_filter}-g{cutoff}-{count}-{digest.hexdigest()}"
            if count
            else None,
            confirmation="Use the present files from now on",
        )

    def results(
        self,
        *,
        folder: str | None = None,
        paths: list[str] | None = None,
        after: str | None = None,
        limit: int = 100,
        outcome: str | None = None,
    ) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Show between 1 and 500 files at a time.")
        if outcome is not None and (
            not isinstance(outcome, str) or outcome not in (*RESULTS, *GROUPS)
        ):
            raise ValueError("Choose a result to show.")
        if after is not None and not isinstance(after, str):
            raise ValueError("Choose a page of saved file comparisons.")
        scope = db.Scope.read(self.factory, folder, paths)
        choices = GROUPS.get(outcome, (outcome,)) if outcome else tuple(RESULTS)
        start, last = _token(after) if after is not None else (choices[0], 0)
        if start not in choices:
            raise ValueError("Choose a page for this result.")
        items: list[dict[str, Any]] = []
        accepted: dict[int, int] = {}
        cursor = None
        for kind in choices[choices.index(start) :]:
            while True:
                take = limit - len(items) + 1
                rows = db.files(
                    self.factory, scope, after=last, last=_MAX_ID, outcome=kind, limit=take
                )
                for file in rows:
                    last = file.id
                    if not file.saved:
                        continue
                    if len(items) == limit:
                        self._with_undo(items, accepted)
                        return {
                            "items": items,
                            "next": cursor,
                            "next_step": NEXT_STEP,
                            "warning": GIVE_UP,
                        }
                    items.append(_result(file))
                    if file.saved["source"] == "accepted" and kind in ("accepted", "same"):
                        accepted[file.id] = file.saved["recorded_at_ns"]
                        items[-1]["_accepted"] = file.id
                    cursor = f"{kind}-{last}"
                if len(rows) < take:
                    break
            last = 0
        self._with_undo(items, accepted)
        return {"items": items, "next": None, "next_step": NEXT_STEP, "warning": GIVE_UP}

    def _busy(self) -> bool:
        registry = self.service.activity
        writes = self.service.desktop_writes_running
        return bool(
            (writes and writes())
            or playback.is_playing()
            or registry.file_read_should_yield(OPERATION)
        )

    def _decision(
        self,
        file: db.File,
        prior: Evidence,
        read: Read,
        remember: bool,
        accept: str | None,
        writes: History,
    ) -> tuple[str, Evidence]:
        version = LEGACY_M4A_VERSION if read.legacy_m4a else sound_version(file.key)

        def fresh(source: str) -> Evidence:
            now = time.time_ns()
            return Evidence(
                read.size,
                read.mtime,
                read.digest,
                source,
                now,
                read.audio,
                version if read.audio else None,
                now if read.audio else None,
            )

        if accept is not None:
            row = file.saved
            if (
                read.problem
                or read.digest != row["observed_sha256"]
                or read.size != row["observed_size"]
                or read.mtime != row["observed_mtime_ns"]
            ):
                raise ValueError("The file changed again. Check it before accepting a new record.")
            return "accepted", fresh("accepted")
        if read.problem:
            return read.problem, prior
        if prior.conflict:
            return "conflict", prior
        if prior.whole and read.digest == prior.whole:
            # The contents, rather than the timestamp, prove this version.
            same = replace(prior, size=read.size, mtime=read.mtime)
            if read.audio and (not prior.audio or version != prior.version):
                same = replace(same, audio=read.audio, version=version, audio_at=time.time_ns())
            return "same", same
        if (
            prior.whole
            and journal_proves(self.factory, file, prior, read.size, read.digest, writes)
        ) or (prior.size is None and writes.converted(file, read.size, read.digest)):
            return "written", fresh("beatneat")
        changed_stamp = prior.size is not None and (read.size, read.mtime) != (
            prior.size,
            prior.mtime,
        )
        if prior.whole and not changed_stamp:
            return "different", prior
        # Only a fresh comparison with matching sound can clear a finding
        # when the whole file still differs after a save.
        unresolved = file.saved.get("outcome") in FINDINGS
        sound = read.audio
        comparable = prior.version == version
        if (
            prior.audio
            and not prior.whole
            and not comparable
            and prior.version == 1 == check_version("audio_payload", file.key)
            and file.path.suffix.casefold() in {".mp3", ".mp2"}
        ):
            sound = read.duplicates_audio
            comparable = True
        if prior.audio and sound is not None and comparable:
            if changed_stamp:
                return ("tags" if prior.audio == sound else "sound_saved"), prior
            if sound != prior.audio:
                return "sound", prior
            if not remember:
                return "audio_same", prior
        elif prior.audio:
            if not comparable and LEGACY_M4A_VERSION in (version, prior.version):
                if not prior.whole:
                    return "audio_unknown", prior
                return ("sound_lost" if sound is None else "different"), prior
            if sound is None and comparable:
                return "sound_lost", prior
            if not prior.whole:
                return "audio_unknown", prior
        if prior.size is not None and read.size < prior.size and read.audio is None:
            return "sound_uncertain", prior
        if changed_stamp:
            if prior.whole and unresolved:
                return "different", prior
            return "saved", prior
        if remember:
            return "remembered", fresh("remembered")
        return "uncovered", prior

    def _accepted(self, scope: db.Scope, accept: str) -> db.File:
        if isinstance(accept, str):
            number = accept.partition("-")[0]
            if number.isdecimal() and len(number) <= 19 and 0 < int(number) <= _MAX_ID:
                rows = db.files(self.factory, scope, after=int(number) - 1, last=int(number))
                if rows and agreement(rows[0]) == accept:
                    return rows[0]
        raise ValueError("This comparison changed. Check the file again.")

    def run(
        self,
        *,
        folder: str | None = None,
        paths: list[str] | None = None,
        speed: str = "gentle",
        hours: float | None = None,
        remember: bool = False,
        accept: str | None = None,
        selected: list[str] | None = None,
        give_up: bool = False,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
        restart_count: Callable[[], None] | None = None,
        controls: Any = None,
    ) -> dict[str, Any]:
        rate = _rate(speed, hours)
        check_options(
            dict(
                paths=paths,
                folder=folder,
                speed=speed,
                hours=hours,
                remember=remember,
                accept=accept,
                selected=selected,
                give_up=give_up,
            )
        )
        latest = checkpoint
        permit: WriterPermit | None = None
        wait = WriteLockWait()
        deadline = time.monotonic() + hours * 3600 if hours is not None else None

        def committed(document: dict[str, Any]) -> None:
            nonlocal latest
            if save_checkpoint:
                save_checkpoint(document)
            latest = document

        def attempt() -> dict[str, Any]:
            nonlocal permit
            if permit is None:
                permit = WriterPermit.admit(self.service)
                if permit is None:
                    raise WriterPermitRefused(
                        "The Library writer is needed to save file comparisons."
                    )
                if controls is not None and callable(getattr(controls, "write_under", None)):
                    controls.write_under(permit)
            return self._compare(
                folder,
                paths,
                speed,
                hours,
                rate,
                deadline,
                remember,
                accept,
                selected,
                give_up,
                progress,
                is_cancelled,
                latest,
                committed,
                controls,
                permit,
                wait,
            )

        # Reads can be busy too. Restart from the committed position under the
        # same writer acquisition and time limit. Never claim uncommitted rows.
        try:
            return retry_when_busy(attempt, attempts=3, delay_seconds=0.1)
        except OperationalError as exc:
            if not is_busy(exc):
                raise
        except _BusySave:
            pass
        saved = latest or {}
        return dict(
            **comparison_undo.receipt(saved.get("decision_run"), saved.get("counts", {})),
            total=saved.get("total", 0),
            **saved.get("left_out", {}),
            processed=saved.get("done", 0),
            counts=saved.get("counts", {}),
            changed_during=saved.get("changed_during", 0),
            changed_items=saved.get("changed_items", []),
            bytes_read=saved.get("bytes_read", 0),
            speed=speed,
            hours=hours,
            measured_mb_s=0.0,
            cancelled=False,
            paused=True,
            stop_reason="database_busy",
            message=_REASONS["database_busy"],
            media_changed=False,
            next_step=NEXT_STEP,
        )

    def _compare(
        self,
        folder: str | None,
        paths: list[str] | None,
        speed: str,
        hours: float | None,
        rate: int,
        deadline: float | None,
        remember: bool,
        accept: str | None,
        selected: list[str] | None,
        give_up: bool,
        progress: Progress | None,
        is_cancelled: Callable[[], bool] | None,
        checkpoint: Mapping[str, Any] | None,
        save_checkpoint: Callable[[dict[str, Any]], None],
        controls: Any,
        permit: WriterPermit,
        wait: WriteLockWait,
    ) -> dict[str, Any]:
        scope = db.Scope.read(self.factory, folder, paths)
        if checkpoint and "roots" in checkpoint:
            # Continue in the original saved folders only, even if new roots
            # were added during Pause. A removed or changed root still fails closed.
            wanted = checkpoint["roots"]
            scope = db.Scope(
                tuple(root for root in scope.roots if str(root.path) in wanted),
                scope.folders,
                scope.paths,
            )
        key = hashlib.sha256(
            repr((scope.identity, remember, accept, selected, give_up)).encode()
        ).hexdigest()
        if checkpoint and checkpoint.get("scope") != key:
            raise ValueError("The saved folders changed. Start a new check.")
        one = None
        choices: dict[int, str] = {}
        selection = None
        if selected is not None:
            choices = {_number(token): token for token in selected}
            selection = db.Selection(ids=tuple(choices))
        elif accept and accept.startswith("filter-"):
            try:
                _, kind, version, _, _ = accept.split("-")
                if not version.startswith("g") or not version[1:].isdecimal() or len(version) > 20:
                    raise ValueError
                cutoff = int(version[1:])
                if cutoff > db.current_generation(self.factory):
                    raise ValueError
            except (ValueError, OverflowError):
                raise ValueError("Preview the saved files again.") from None
            selection = _selection(kind, cutoff)
        elif accept is not None:
            one = self._accepted(scope, accept)
            if one.saved["outcome"] not in (*SAVES, *UNHEARD):
                raise ValueError(GIVE_UP)
        run_id: str | None = getattr(controls, "run_id", None)
        # One Undo covers the whole decision, also when a Pause split its run in two.
        decision_run = None
        agreement_run = None
        expires = None
        if selection:
            # The run flusher can trail more than one committed page. The progress saved
            # with that page belongs to this run alone, never to a later agreement.
            owner = (checkpoint or {}).get("agreement_run")
            agreement_run = run_id or owner or uuid4().hex
            expires = datetime.now(UTC) + timedelta(
                days=self.service._settings().operation_run_retention_days
            )
            with self.factory() as session:
                for item in (run_id, getattr(controls, "resumed_from", None), owner):
                    if not item:
                        continue
                    kept = ProviderCacheRepository(session).get(
                        provider=db.AGREEMENT_PROGRESS, key=item
                    )
                    if (
                        kept
                        and kept.payload.get("scope") == key
                        and kept.payload.get("agreement_run") == item
                        and isinstance(finished := kept.payload.get("done"), int)
                        and finished > int((checkpoint or {}).get("done", 0))
                    ):
                        checkpoint = kept.payload
        if one or selection:
            kept_run = (checkpoint or {}).get("decision_run")
            decision_run = kept_run or comparison_undo.decision_run(run_id)
        if checkpoint:
            total, size, last, after = (
                int(checkpoint[n]) for n in ("total", "size", "last", "after")
            )
        elif one:
            total, size, last, after = 1, one.size, one.id, one.id - 1
        elif selected:
            reviewed = db.files(
                self.factory, scope, after=0, last=max(choices), selection=selection, limit=500
            )
            if len(reviewed) != len(choices) or any(
                row.saved.get("outcome") not in FINDINGS or agreement(row) != choices[row.id]
                for row in reviewed
            ):
                raise ValueError("Select current findings to give up their earlier records.")
            total, size, last, after = (
                len(choices),
                sum(row.size for row in reviewed),
                max(choices),
                0,
            )
        elif selection and accept:
            review = self._review(scope, kind, cutoff)
            if review["use_present"] != accept:
                raise ValueError("The saved versions changed. Preview the files again.")
            total, size, last, after = (
                review["use_count"],
                review["use_bytes"],
                review["use_last"],
                0,
            )
        else:
            total, size, last = scope.counts(self.factory)
            after = 0
        saved = checkpoint or {}
        # What this check never reads, counted with its total. A decision is about its files only.
        left_out: dict[str, int] = saved.get("left_out") or (
            {} if one or selection else scope.left_out(self.factory, total).document()
        )
        done = int(saved.get("done", 0))
        counts: Counter[str] = Counter(saved.get("counts", {}))
        previous = int(saved.get("bytes_read", 0))
        finished_size = int(saved.get("finished_size", 0))
        start = time.monotonic()
        pending: list[dict[str, Any]] = []
        reason = None
        held_at = start
        last_report = start
        reader = Reader(rate, self._busy)
        file_start = 0
        file_bytes = 0
        reading_progress = getattr(controls, "file_read_progress", None)

        def show(message: str = "") -> None:
            nonlocal last_report
            last_report = time.monotonic()
            if not progress and not reading_progress:
                return
            read = reader.pace.count
            seconds = last_report - start
            if not message and reader.pace.waiting:
                message = "Waiting for other work to finish."
            position = dict(done=done, total=total, bytes_read=previous + read, bytes_total=size)
            if not message and read and seconds > 0:
                speed_now = read / seconds
                partial = min(file_bytes, read - file_start)
                remaining = math.ceil(max(0, size - finished_size - partial) / speed_now)
                position.update(bytes_per_second=max(1, round(speed_now)), eta_seconds=remaining)
                message = f"{speed_now / 1e6:.1f} MB/s · About {remaining:,} seconds left"
            if reading_progress:
                reading_progress(position, message or "Reading files")
            elif progress:
                progress(done, total, message or "Reading files")

        def poll() -> None:
            if is_cancelled and is_cancelled():
                raise Interrupted("cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise Interrupted("session_limit")
            if time.monotonic() - last_report >= 0.5:
                show()

        retry_pages = int(saved.get("retry_pages", 0))
        retry_page = int(saved.get("retry_page", 0))
        retry_after = int(saved.get("retry_after", 0))
        previous_run = saved.get("retry_run")
        if previous_run and previous_run != run_id and retry_page < retry_pages:
            if not run_id:
                raise ValueError("Continue this file check from its saved run.")
            with self.factory.begin() as session:
                wait.begin_immediate(session)
                if not permit.holds_lease_in(session):
                    raise WriterPermitRefused("The Library writer changed.")
                db.copy_retries(session, previous_run, run_id, retry_page, retry_pages)
        # Direct synchronous calls have no run row or durable checkpoint. They
        # keep the same pages in memory, sharing the list with a cursor per save.
        memory: list[list[tuple[int, str]]] = saved.get("retry_memory", [])[:retry_pages]
        changed_during = int(saved.get("changed_during", 0))
        changes: list[dict[str, Any]] = list(saved.get("changed_items", []))

        def position(rejected: set[int], queue: dict[int, str]) -> dict[str, Any]:
            new_counts = counts.copy()
            new_changes = changes.copy()
            changed = changed_during
            for row in pending:
                number = row["inventory_record_id"]
                if number in rejected:
                    new_counts[row["verdict"]] -= 1
                    new_counts["unstable"] += 1
                if queue.get(number) == "unstable":
                    changed += 1
                    if len(new_changes) < 100:
                        new_changes.append(
                            {
                                "id": number,
                                "path": row["path"],
                                "result": "Changed while this check ran",
                            }
                        )
            return dict(
                scope=key,
                roots=[str(root.path) for root in scope.roots],
                total=total,
                left_out=left_out,
                size=size,
                last=last,
                after=after,
                done=done,
                counts=dict(+new_counts),
                retry_run=run_id,
                retry_pages=retry_pages + bool(queue),
                retry_page=retry_page,
                retry_after=retry_after,
                **({"agreement_run": agreement_run} if agreement_run else {}),
                **({"decision_run": decision_run} if decision_run else {}),
                **({"retry_memory": memory} if not run_id and memory else {}),
                changed_during=changed,
                changed_items=new_changes,
                bytes_read=previous + reader.pace.count,
                finished_size=finished_size,
            )

        def save_page() -> dict[str, Any]:
            with self.factory.begin() as session:
                # Take the writer slot before reading the lease so a concurrent
                # writer cannot invalidate this transaction's read snapshot.
                wait.begin_immediate(session)
                if not permit.holds_lease_in(session):
                    raise WriterPermitRefused("The Library writer changed.")
                accepted = [row for row in pending if row["verdict"] == "accepted"]
                before = comparison_decisions.earlier(
                    session, [row["inventory_record_id"] for row in accepted]
                )
                rejected = db.save(session, pending)
                if decision_run:
                    comparison_decisions.record(
                        session,
                        decision_run,
                        [r for r in accepted if r["inventory_record_id"] not in rejected],
                        before,
                    )
                queue: dict[int, str] = {}
                for row in pending:
                    number = row["inventory_record_id"]
                    verdict = "unstable" if number in rejected else row["verdict"]
                    if not row["retrying"] and verdict in {"unstable", "missing"}:
                        queue[number] = verdict
                if run_id and queue:
                    db.save_retries(session, run_id, retry_pages, queue)
                document = position(rejected, queue)
                if queue and not run_id:
                    # Replace any uncommitted page after a busy retry.
                    memory[retry_pages:] = [list(queue.items())]
                    document["retry_memory"] = memory
                if agreement_run:
                    ProviderCacheRepository(session).upsert(
                        provider=db.AGREEMENT_PROGRESS,
                        key=agreement_run,
                        payload=document,
                        expires_at=expires,
                    )
                return document

        def flush() -> None:
            nonlocal held_at, changed_during, retry_pages, counts, changes
            if pending:
                try:
                    document = retry_when_busy(save_page, attempts=3, delay_seconds=0.1)
                except OperationalError as exc:
                    if not is_busy(exc):
                        raise
                    raise _BusySave from exc
                retry_pages = document["retry_pages"]
                counts = Counter(document["counts"])
                changes = document["changed_items"]
                changed_during = document["changed_during"]
                pending.clear()
            else:
                document = position(set(), {})
            save_checkpoint(document)
            held_at = time.monotonic()

        def check(file: db.File, index: Any, *, retry_cause: str | None = None) -> None:
            nonlocal file_start, file_bytes, after, done, finished_size, retry_after
            poll()
            file_start = reader.pace.count
            file_bytes = file.size
            prior = earlier(file, index)
            token = agreement(file)
            if one and not retry_cause and token != accept:
                raise ValueError("This comparison changed. Check the file again.")
            # A stale or failed selection may be compared again but must never
            # authorize the next version of these bytes.
            use = accept if one and not retry_cause else None
            if (
                selection
                and not retry_cause
                and token
                and (
                    choices.get(file.id) == token if choices else file.saved.get("outcome") in SAVES
                )
            ):
                use = token
            if not file.path.is_absolute() or normalize_path(file.path) != file.key:
                result = Read(problem="unreadable")
            else:
                result = reader.read(file.path, True, poll)
            if (
                use
                and selection
                and (
                    result.problem
                    or result.digest != file.saved["observed_sha256"]
                    or result.size != file.saved["observed_size"]
                    or result.mtime != file.saved["observed_mtime_ns"]
                )
            ):
                use = None
            outcome, baseline = self._decision(file, prior, result, remember, use, writes)
            # A finding stays until the file is read again. Any other result gives way to what is
            # true now: that the file is gone, or could not be read.
            keep = outcome in _READ_PROBLEMS and file.saved.get("outcome") in FINDINGS
            candidate = outcome in (*SAVES, *UNHEARD, *FINDINGS)
            observed = file.saved if keep else {}
            if keep:
                baseline = Evidence.saved(file.saved)
            pending.append(
                {
                    **baseline.for_save(),
                    "inventory_record_id": file.id,
                    "verdict": outcome,
                    "retrying": bool(retry_cause) or result.exhausted,
                    "path_key": db.path_key(file.key),
                    "outcome": observed.get("outcome", outcome),
                    "last_problem": outcome if keep else None,
                    "checked_at_ns": time.time_ns(),
                    "observed_size": result.size if candidate else observed.get("observed_size"),
                    "observed_mtime_ns": result.mtime
                    if candidate
                    else observed.get("observed_mtime_ns"),
                    "observed_sha256": result.digest
                    if candidate
                    else observed.get("observed_sha256"),
                    "previous": file.previous,
                    "key": file.key,
                    "path": str(file.path),
                    "scan_size": file.size,
                    "scan_time": file.mtime,
                }
            )
            counts[outcome] += 1
            if retry_cause:
                counts[retry_cause] -= 1
                retry_after = file.id
            else:
                after = file.id
                done += 1
                finished_size += file.size
            file_bytes = 0
            if len(pending) >= db.PAGE or time.monotonic() - held_at >= 1:
                flush()
            show()

        flush()
        show("Checking earlier records")
        try:
            poll()
            with (
                reader,
                manifests(self.service.paths.data_dir, poll) as index,
                history(self.factory, poll) as writes,
            ):
                for batch in db.pages(
                    self.factory, scope, after=after, last=last, selection=selection
                ):
                    for file in batch:
                        check(file, index)
                flush()
                # Re-query only the affected IDs, once. Never open an old name
                # submitted by a stale snapshot, or follow a move out of scope.
                while retry_page < retry_pages:
                    poll()
                    retry = (
                        db.retries(self.factory, run_id, retry_page)
                        if run_id
                        else dict(memory[retry_page])
                    )
                    fresh = {
                        file.id: file
                        for file in db.files(
                            self.factory,
                            scope,
                            after=retry_after,
                            last=last,
                            legacy=True,
                            selection=db.Selection(ids=tuple(retry)),
                            limit=len(retry),
                        )
                    }
                    for number, cause in retry.items():
                        if number <= retry_after:
                            continue
                        if number in fresh:
                            check(fresh[number], index, retry_cause=cause)
                            continue
                        counts[cause] -= 1
                        counts["gone"] += 1
                        retry_after = number
                        for item in changes:
                            if item["id"] == number:
                                item["result"] = "No longer in the Library"
                    retry_page += 1
                    retry_after = 0
                    if pending:
                        flush()
                if done < total:
                    # A frozen filter can also lose rows because another check
                    # replaced the version that was agreed to during a pause.
                    changed = selection is not None and not selection.ids
                    counts["selection_changed" if changed else "gone"] += total - done
                    changed_during += total - done
                    done = total
        except Interrupted as exc:
            reason = str(exc)
        flush()
        elapsed = max(0.000001, time.monotonic() - start)
        return dict(
            **comparison_undo.receipt(decision_run, counts),
            total=total,
            **left_out,
            processed=done,
            counts=dict(+counts),
            changed_during=changed_during,
            changed_items=changes,
            bytes_read=previous + reader.pace.count,
            speed=speed,
            hours=hours,
            measured_mb_s=round(reader.pace.count / elapsed / 1e6, 2),
            cancelled=reason == "cancelled",
            paused=reason in _REASONS,
            stop_reason=reason,
            message=_REASONS.get(reason or ""),
            media_changed=False,
            next_step=NEXT_STEP,
        )
