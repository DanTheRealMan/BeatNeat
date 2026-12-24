"""The Full decode check window (0.8.37 part RP).

Tools > Audio files > Full decode check and Home's "files failed the full decode check" line open
it. It runs ``library.decode_verify.audit`` to read audio and store the verification results, and
lists what it found (``library.decode_verify.findings``):

* the summary line: "Verified 120,345 of 147,907 files · 9 damaged · 3 can't be decoded · 4,210
  changed since verified" (verified: decoded to its end and checked whole, 0.8.64);
* **Which files**: the files not verified yet (the default: a run decodes only new and changed
  files), also those not verified since a date, or every file again;
* **Verify** starts the run; **Pause** holds it before the next file and **Continue** goes on;
  **Cancel** (0.8.61, instead of Stop; it asks first) ends it and discards the run, keeping
  every result so far (Verify again checks the rest). The progress line says "X of Y files done
  · N%" and the time left, paused time excluded (``application/job_progress``);
* the list of damaged, undecodable and worth-a-look files with what the decode found, in plain
  words; **Replace from backup…** previews and runs ``audio.replace_from_backup`` for the
  selected damaged MP3 and FLAC files (the lossless repair's confirmation).

Reads and runs use the desktop writer or the verified local automation writer. Both run off the
GUI thread (``TaskRunner``). The server records Pause, Continue and Cancel on the same durable
run. Closing the window hides it; a running check goes on. ``shutdown`` (the main window's close)
pauses it (a server run keeps its progress for Continue).

0.8.58: the check writes nothing, so the window shows the three read-only steps of the Tools page
(``tool_catalog.tool_steps``): Choose what to check (Which files), Run (the check, also while
paused) and Results (the finished check and its list). Replace from backup… acts on a result: it
is a separate repair with its own preview and confirmation.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Final
from uuid import uuid4

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.automation.desktop_server import DesktopServer
from beatneat.domain.decode_verify import GLITCH_CODE, VERDICT_LABELS
from beatneat.messages import Catalog, Message, using_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.activity_jobs import job_progress
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.service_task import Progress, TaskRunner, Work
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator
from beatneat.ui.tool_server_service import ToolWritePreview, ToolWriteRoute

INTRO: Final = words.DECODE_INTRO.text
# Layout keys and mode values are independent of the language shown on screen.
_COLUMNS: Final = (
    words.DECODE_FILE,
    words.DECODE_VERDICT,
    words.DECODE_FINDINGS,
    words.DECODE_VERIFIED_AT,
)
HEADERS: Final = tuple(label.text for label in _COLUMNS)
_MODES: Final = (
    (words.DECODE_MISSING, "missing"),
    (words.DECODE_SINCE, "not_verified_since"),
    (words.DECODE_ALL, "all"),
    (words.DECODE_STREAM, "stream_only"),
)
MODES: Final = tuple((label.text, value) for label, value in _MODES)
_VERDICT_NAMES: Final = {
    "verified": words.DECODE_VERIFIED,
    "attention": words.DECODE_ATTENTION,
    "damaged": words.DECODE_DAMAGED,
    "undecodable": words.DECODE_UNDECODABLE,
    "decoder_missing": words.DECODE_DECODER_MISSING,
}
# 0.8.64: the files the glitch check alone reads at once, by default and at most.
STREAM_WORKERS: Final = 2
MAX_STREAM_WORKERS: Final = 8
_NOT_WHOLE: Final = ("partial", "too_large", "too_slow", "unwalkable")
_NOT_READ: Final = (
    "unavailable",
    "unreadable",
    "not_a_plain_file",
    "changed_since_scan",
    "changed_during_check",
)
# The files in a row that could not be read which pause it on a share that answers
# (automation/decode_verify_runs.MAX_UNREAD_IN_A_ROW).
_UNREAD_IN_A_ROW: Final = 8
LISTED: Final = ("damaged", "undecodable", "attention")
# Review T1008t: the Verdict of a saved result judged with an earlier header finding.
HEADER_RECHECK_SUFFIX: Final = words.DECODE_RECHECK.text
# Review T1008q: the states of saved results a run's totals give per file (a decode's verdicts, or
# the glitch check alone's walk states); a part's other states are its files without a result.
_VERDICTS: Final = frozenset({*VERDICT_LABELS, "decoded_not_fully_checked"})
_SAVED_WALK_STATES: Final = frozenset({"checked", *_NOT_WHOLE})
REPLACEABLE: Final = frozenset({".mp3", ".flac"})
REFRESH_MS: Final = 1_000
_AUDIT: Final = "library.decode_verify.audit"
_FINDINGS: Final = "library.decode_verify.findings"


def summary_text(summary: Mapping[str, Any] | None) -> str:
    """ "Verified 120,345 of 147,907 files · 9 damaged · 3 can't be decoded · 4,210 changed since
    verified"."""

    if not summary:
        return words.DECODE_RESULT_LOADING()
    verified = int(summary.get("verified_current") or 0)
    unchecked = int(summary.get("not_fully_checked") or 0)
    total = int(summary.get("in_scope") or 0)
    parts = [words.DECODE_RESULT_VERIFIED(done=verified, total=total)]
    if unchecked:
        parts.append(words.DECODE_RESULT_PARTIAL(count=unchecked))
    undecodable = int(summary.get("undecodable") or 0)
    damaged = int(summary.get("damaged") or 0) - undecodable
    if damaged > 0:
        parts.append(words.DECODE_RESULT_DAMAGE(n=damaged))
    if undecodable:
        parts.append(words.DECODE_RESULT_UNDECODABLE(n=undecodable))
    # 0.8.64: information, apart from the damage.
    glitches = int(summary.get("glitches") or 0)
    if glitches:
        parts.append(words.DECODE_RESULT_GLITCH(n=glitches))
    coverage = summary.get("glitch_check")
    if isinstance(coverage, Mapping):
        songs, checked = int(coverage.get("mp3") or 0), int(coverage.get("checked") or 0)
        if checked < songs:
            parts.append(words.DECODE_RESULT_COVERAGE(done=checked, total=songs))
    changed = int(summary.get("changed_since_verified") or 0)
    if changed:
        parts.append(words.DECODE_RESULT_CHANGED(count=changed))
    oldest = summary.get("oldest_verified_at")
    if isinstance(oldest, str) and oldest and int(summary.get("current_results") or 0):
        parts.append(words.DECODE_RESULT_OLDEST(date=oldest[:10]))
    return " · ".join(parts)


def _cumulative(result: Mapping[str, Any]) -> Mapping[str, Any]:
    """Review T1008q: ``result`` with the run's totals per file (``run_totals``, a part after
    Continue: every part, a file checked again counting once, by its latest result) in place of
    the part's saved counts; the part's own reasons for files without a result stay."""

    totals = result.get("run_totals")
    if not isinstance(totals, Mapping):
        return result
    saved_states = set(_SAVED_WALK_STATES if result.get("mode") == "stream_only" else _VERDICTS)
    part = result.get("by_status")
    counts = {
        str(state): int(count or 0)
        for state, count in (part if isinstance(part, Mapping) else {}).items()
        if str(state) not in saved_states
    }
    saved = totals.get("by_status")
    counts.update(
        {str(state): int(count or 0) for state, count in dict(saved or {}).items() if count}
    )
    return {
        **result,
        "stored": int(totals.get("files") or 0),
        "by_status": counts,
        "glitches": int(totals.get("glitches") or 0),
        "not_fully_checked": int(totals.get("not_fully_checked") or 0),
        # Review T1008t: the files it counted before and could not check again (still to do).
        "still_to_do": int(totals.get("unchecked") or 0),
    }


def _in_run(result: Mapping[str, Any]) -> int:
    """Review T1008r: the files of the check over all its parts (``run_totals`` ``in_run``, a
    part after Continue), else the part's selection: "nothing to do" is said only when the
    check as a whole had nothing to check."""

    totals = result.get("run_totals")
    if isinstance(totals, Mapping) and "in_run" in totals:
        return int(totals.get("in_run") or 0)
    return int(result.get("selected") or 0)


def _display_step(sentence: str, result: Mapping[str, Any]) -> str:
    """Only localize an exact service offer. Other advice stays as received."""
    if sentence == words.DECODE_RESULT_CONTINUE_STREAM.text:
        return words.DECODE_RESULT_CONTINUE_STREAM()
    limit = result.get("limit")
    if (
        type(limit) is int
        and limit > 0
        and sentence == f"Continue checks up to {plural(limit, 'more file')}."
    ):
        return words.DECODE_RESULT_LIMIT(n=limit)
    return sentence


def _step_text(result: Mapping[str, Any], said: str) -> str:
    """Review T1008s: the sentences of the service's ``next_step`` the summary ``said`` does not
    say yet (a scan first, a Full decode check, the limit of each Continue), so both desktop
    paths show the step an API client gets; the plain offer to Continue is left out where the
    summary offers it already ("" when nothing is left)."""

    step = result.get("next_step")
    if not isinstance(step, str) or not step.strip():
        return ""
    # Compare the service's English sentences with our English summary, never a draft.
    if viewing_draft():
        with using_catalog(Catalog("en")):
            said = _stream_summary(result)
    known = said.casefold()
    extra = [
        _display_step(sentence, result)
        for sentence in re.split(r"(?<=[.!?])\s+", step.strip())
        if sentence.casefold() not in known
        and not (sentence.startswith("Continue the Full decode check") and "continue" in known)
    ]
    return f" {' '.join(extra)}" if extra else ""


def stream_result_text(result: Mapping[str, Any]) -> str:
    """0.8.64: one plain sentence about a run of the glitch check alone (mode ``stream_only``)."""

    result = _cumulative(result)
    text = _stream_summary(result)
    return text + _step_text(result, text) + words.INTEGRITY_RECHECK_UNCHANGED()


def _stream_summary(result: Mapping[str, Any]) -> str:
    statuses = result.get("by_status")
    counts = statuses if isinstance(statuses, Mapping) else {}
    stored = int(result.get("stored") or 0)
    glitches = int(result.get("glitches") or 0)
    said = words.DECODE_RESULT_GLITCH(n=glitches) if glitches else words.DECODE_RESULT_NONE()
    if result.get("status") in {"stopped", "paused"}:
        reason = result.get("stop_reason")
        done = words.DECODE_RESULT_STREAM_SAVED(n=stored, detail=said)
        if reason == "source_unreachable":
            text = words.DECODE_RESULT_OUTAGE(detail=done)
        elif reason == "share_unavailable" and result.get("share_not_answering"):
            # Review T1008r: the check of the run's walks on disk met a share that did not answer
            # (review T1008s: the step, added below, says so and what to do).
            text = (
                words.DECODE_RESULT_PAUSED(detail=done)
                if result.get("next_step")
                else f"{words.DECODE_RESULT_NOT_ANSWERING()} {done}."
            )
        elif reason == "share_unavailable":
            text = words.DECODE_RESULT_ROW(count=_UNREAD_IN_A_ROW, detail=done)
        elif reason == "read_again":
            # Review T1008l: files left to read again, each under its few tries (review T1008s:
            # in the step's words, which the summary then adds to: a scan first, say).
            again = int(result.get("read_again") or 0)
            text = words.DECODE_RESULT_RETRY_STREAM(n=again, detail=done)
        else:
            text = words.DECODE_RESULT_STREAM_CANCELLED(detail=done)
    elif not _in_run(result):
        text = (
            words.DECODE_RESULT_NO_STREAM()
            if int(result.get("waiting_for_full_check") or 0)
            else words.DECODE_RESULT_ALL_STREAM()
        )
    elif not stored and _unsaved(counts):
        text = words.DECODE_RESULT_STREAM_MISSING()
    elif not stored and _changed(result):
        # Review T1008s: every walk of the run is of bytes no longer on disk (the step says why).
        text = words.DECODE_RESULT_STREAM_OLD()
    else:
        text = words.DECODE_RESULT_STREAM(n=stored, detail=said)
    part = sum(int(counts.get(state) or 0) for state in _NOT_WHOLE)
    if part:
        text += " " + words.DECODE_RESULT_ONLY_PART(n=part)
    unread = sum(int(counts.get(state) or 0) for state in _NOT_READ)
    if unread:
        text += " " + words.DECODE_RESULT_UNREAD(n=unread)
    text += _unsaved_text(counts, words.DECODE_RESULT_MP3)
    # Review T1008h: their decode was judged under another sensitivity; the full check judges
    # them again under the chosen one, and the glitch check alone takes them after.
    waiting = int(result.get("waiting_for_full_check") or 0)
    if waiting:
        text += " " + words.DECODE_RESULT_WAITING(n=waiting)
    return text


def _changed(result: Mapping[str, Any]) -> int:
    """Review T1008s: the files of the run whose saved result is no longer of their bytes."""

    totals = result.get("run_totals")
    return int(totals.get("changed") or 0) if isinstance(totals, Mapping) else 0


def _unsaved(counts: Mapping[str, Any]) -> int:
    """Review T1008j: the files measured whose result was not saved."""

    return sum(int(counts.get(state) or 0) for state in ("not_saved", "superseded", "needs_scan"))


def _unsaved_text(counts: Mapping[str, Any], noun: Message) -> str:
    """Review T1008j: why measured files have no result, in words ("" when none)."""

    text = ""
    for state, reason in (
        ("needs_scan", words.DECODE_RESULT_SCAN),
        ("superseded", words.DECODE_RESULT_NEWER),
        ("not_saved", words.DECODE_RESULT_REFUSED),
    ):
        count = int(counts.get(state) or 0)
        if count:
            text += " " + reason(n=count, files=noun(n=count))
    return text


def result_text(result: Mapping[str, Any]) -> str:
    """One plain sentence about a finished run. Verified are the files the run decoded to their
    end and checked whole (0.8.64: of what it stored, not of what it went through)."""

    if result.get("mode") == "stream_only":
        return stream_result_text(result)
    result = _cumulative(result)
    statuses = result.get("by_status")
    counts = statuses if isinstance(statuses, Mapping) else {}
    kept = int(result.get("kept_earlier") or 0)
    failed = int(result.get("not_completed") or 0)
    gone = int(result.get("unavailable") or 0)
    changed = int(result.get("changed") or 0)
    unchecked = int(result.get("not_fully_checked") or 0)
    undecodable = int(counts.get("undecodable") or 0)
    done = max(0, int(result.get("stored") or 0) - unchecked - undecodable)
    damaged = int(counts.get("damaged") or 0)
    if result.get("status") == "stopped":
        text = words.DECODE_RESULT_CANCELLED(n=done)
    elif result.get("share_not_answering"):
        # Review T1008r: the check of the run's credits on disk met a share that did not answer.
        text = words.DECODE_RESULT_NOT_ANSWERING() + " " + words.DECODE_RESULT_SO_FAR(n=done)
    elif not _in_run(result):
        text = words.DECODE_RESULT_CURRENT()
    elif not int(result.get("stored") or 0) and _unsaved(counts):
        text = words.DECODE_RESULT_NO_RESULT()
    else:
        text = words.DECODE_RESULT_DONE(n=done)
    if unchecked:
        text += " " + words.DECODE_RESULT_INCOMPLETE(n=unchecked)
    if failed:
        text += " " + words.DECODE_RESULT_FAILED(n=failed)
    if gone:
        text += " " + words.DECODE_RESULT_GONE(n=gone)
    if changed:
        text += " " + words.DECODE_RESULT_CHANGED_DURING(n=changed)
    to_do = int(result.get("still_to_do") or 0)
    if to_do:
        # Review T1008t: counted in an earlier part, not checked again now.
        text += " " + words.DECODE_RESULT_TO_DO(n=to_do)
    text += _unsaved_text(counts, words.DECODE_RESULT_FILES)
    if damaged:
        text += " " + words.DECODE_RESULT_DAMAGE(n=damaged) + "."
    if undecodable:
        text += " " + words.DECODE_RESULT_UNDECODABLE(n=undecodable) + "."
    rechecked = int(result.get("glitch_recheck") or 0)
    if rechecked:
        text += " " + words.DECODE_RESULT_GLITCH_AGAIN(n=rechecked)
    checked = int(result.get("checksum_recheck") or 0)
    if checked:
        text += " " + words.DECODE_RESULT_CHECKSUM(n=checked)
    glitches = int(result.get("glitches") or 0)
    if glitches:
        text += " " + words.DECODE_RESULT_GLITCH(n=glitches) + "."
    if kept:
        text += " " + words.DECODE_RESULT_KEPT(n=kept)
    if not result.get("decoder_available", True):
        text += " " + words.DECODE_RESULT_FFMPEG()
    if result.get("stop_reason") == "read_again":
        # Review T1008l: the run paused for the files it left to check again.
        again = int(result.get("read_again") or 0)
        text += " " + words.DECODE_RESULT_RETRY(n=again)
    if note := result.get("scan_error_note"):
        text += f" {note}"
    return text + _limit_text(result) + words.INTEGRITY_RECHECK_UNCHANGED()


def _limit_text(result: Mapping[str, Any]) -> str:
    """Review T1008n: a limited check that can go on checks up to its limit again on each
    Continue ("" for a finished check or one without a limit). Review T1008o: said only when
    the check's step offers Continue (files are left), as its ``next_step`` says it."""

    limit = result.get("limit")
    if result.get("status") not in {"stopped", "paused"} or isinstance(limit, bool):
        return ""
    if not isinstance(limit, int) or limit < 1:
        return ""
    sentence = f"Continue checks up to {plural(limit, 'more file')}."
    return (
        " " + words.DECODE_RESULT_LIMIT(n=limit)
        if sentence in str(result.get("next_step") or "")
        else ""
    )


class RunToken:
    """The run's pause and stop, shared with its thread: ``cancelled`` waits while paused.

    0.8.61: ``stop`` ends the local check and pauses a server run (its progress kept, as when
    the window closes); ``cancel`` also tells the server run to discard it."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._running = threading.Event()
        self._running.set()
        self.discard = False

    def stop(self) -> None:
        self._stop.set()
        self._running.set()

    def cancel(self) -> None:
        self.discard = True
        self.stop()

    def pause(self) -> None:
        if not self._stop.is_set():
            self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @property
    def paused(self) -> bool:
        return not self._running.is_set() and not self.stopped

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def server_control(self) -> str | None:
        if self.stopped:
            return "cancel" if self.discard else "pause"
        return "pause" if self.paused else None

    def cancelled(self) -> bool:
        """Asked between files: holds while paused, True once stopped."""

        while not self._running.wait(0.1):
            if self._stop.is_set():
                return True
        return self._stop.is_set()


@dataclass(frozen=True, slots=True)
class _PausedDecode:
    server: DesktopServer
    run_id: str


@dataclass(frozen=True, slots=True)
class _PausedLocal:
    """0.8.64 (review T1008f): a check this window ran that paused itself (the network share
    stopped answering): Continue runs it again with its original choices, from where it stopped
    (the files the outage left unread first); Cancel ends it, keeping every result."""

    arguments: Mapping[str, Any]
    started_at: str
    processed: int
    attempted_through: str | None
    # Review T1008g: what the check did before the pause (its counts), carried into the
    # progress and the result after Continue.
    earlier: Mapping[str, Any]
    # Review T1008h: the seconds it worked before the pause (paused time left out), so the time
    # left after Continue is estimated over the whole check.
    seconds: float = 0.0


def _int(document: Mapping[str, Any], key: str) -> int:
    value = document.get(key)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _with_earlier(earlier: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any]:
    """A check's result after Continue, counting what it did before the pause too."""

    if not earlier:
        return dict(result)
    if isinstance(result.get("run_totals"), Mapping):
        # Review T1008q: the service's totals per file over every part (no counts added up
        # here, so a file checked again counts once); the files done, by the run's position.
        merged = dict(_cumulative(result))
        position = result.get("checkpoint")
        done = position.get("processed") if isinstance(position, Mapping) else None
        if isinstance(done, int) and not isinstance(done, bool):
            merged["processed"] = done
        else:
            merged["processed"] = int(earlier.get("processed") or 0) + _int(result, "processed")
    else:
        merged = dict(result)
        for key in ("processed", "stored", "glitches"):
            merged[key] = int(earlier.get(key) or 0) + int(result.get(key) or 0)
        statuses: dict[str, int] = {}
        for counts in (earlier.get("by_status"), result.get("by_status")):
            for state, count in (counts if isinstance(counts, Mapping) else {}).items():
                statuses[str(state)] = statuses.get(str(state), 0) + int(count or 0)
        merged["by_status"] = statuses
    merged["selected"] = int(earlier.get("selected") or 0)
    # Review T1008i: the files left waiting for a judgement made again, in every part. Review
    # T1008j: and the files Continue does not take again (the latest, when more).
    from beatneat.automation.decode_verify_runs import MAX_SKIPPED

    for field, most in (("deferred", None), ("skipped", MAX_SKIPPED)):
        listed: dict[str, None] = {}
        for part in (earlier.get(field), result.get(field)):
            for key in part if isinstance(part, list) else ():
                listed.pop(str(key), None)
                listed[str(key)] = None
        keys = list(listed)
        merged[field] = keys if most is None else keys[-most:]
    # Review T1008k: the read tries (the latest part counts all), and the run's key.
    for field in ("unread", "run"):
        latest = result.get(field, earlier.get(field))
        if latest is not None:
            merged[field] = latest
    return merged


def _follow_server(
    server: DesktopServer,
    arguments: Mapping[str, Any],
    token: RunToken,
    progress: Progress,
    *,
    resume_id: str | None = None,
) -> dict[str, Any] | _PausedDecode:
    result = server.run_operation(
        _AUDIT, arguments, progress=progress, control=token.server_control, resume_id=resume_id
    )
    paused_id = result.get("desktop_paused_run_id")
    if isinstance(paused_id, str):
        return _PausedDecode(server, paused_id)
    if result.get("cancelled"):
        result["status"] = "stopped"
    return result


class DecodeVerifyDialog(QDialog):
    """The Full decode check window (see the module)."""

    def __init__(
        self, window: Any, parent: QWidget | None = None, *, embedded: bool = False
    ) -> None:
        super().__init__(parent if parent is not None else window)
        self._embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self._window = window
        self.setObjectName("decodeVerifyDialog")
        self.setWindowTitle(words.TOOLS_CATALOG_DECODE_VERIFY_NAME())
        self.setAccessibleName(words.TOOLS_CATALOG_DECODE_VERIFY_NAME())
        self.setModal(False)
        self.resize(960, 600)
        self._service: Any = None
        self._closed = False
        self._token: RunToken | None = None
        self._paused_run: _PausedDecode | _PausedLocal | None = None
        # 0.8.64: the choices, start and files done before of the check running in this window.
        self._local_run: tuple[Mapping[str, Any], str, int, Mapping[str, Any]] | None = None
        # Review T1008h: a Continue's seconds worked before the pause (None: a new check).
        self._progress_carried: float | None = None
        self._verify_on_server = False
        self._items: list[dict[str, Any]] = []
        self._summary: Mapping[str, Any] | None = None
        self._progress = ScopeProgress()
        self._finished = False
        self._replace_stop = threading.Event()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(lambda _busy: self._update_buttons())
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._on_read)
        self._reader.failed.connect(self._on_read_failed)
        self._ticker = QTimer(self)
        self._ticker.setInterval(REFRESH_MS)
        self._ticker.timeout.connect(self._show_progress)

        layout = QVBoxLayout(self)
        self.steps = StepIndicator(names=tool_steps("decode_verify"))
        self.steps.setObjectName("decodeVerifySteps")
        layout.setSpacing(8)
        if embedded:
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout.setContentsMargins(16, 16, 16, 16)
            heading = QLabel(words.TOOLS_CATALOG_DECODE_VERIFY_NAME())
            heading.setProperty("typeStyle", "title")
            layout.addWidget(heading)
            layout.addWidget(self.steps)
        intro = QLabel(words.DECODE_INTRO())
        intro.setObjectName("decodeVerifyIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.summary_label = QLabel(summary_text(None))
        self.summary_label.setObjectName("decodeVerifySummaryLabel")
        self.summary_label.setProperty("typeStyle", "bodyStrong")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        choose = QHBoxLayout()
        which = QLabel(words.DECODE_WHICH())
        choose.addWidget(which)
        self.mode = QComboBox()
        which.setBuddy(self.mode)
        self.mode.setObjectName("decodeVerifyModeComboBox")
        self.mode.setAccessibleName(words.DECODE_SCOPE())
        for label, value in _MODES:
            self.mode.addItem(label(), value)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        choose.addWidget(self.mode)
        self.since = QDateEdit()
        self.since.setObjectName("decodeVerifySinceDateEdit")
        self.since.setAccessibleName(words.DECODE_DATE())
        self.since.setCalendarPopup(True)
        self.since.setDisplayFormat("yyyy-MM-dd")
        self.since.setDate(QDate.currentDate().addMonths(-6))
        self.since.setVisible(False)
        # 0.8.64: the files the glitch check alone reads at once (gentle on a network share).
        self.workers = QSpinBox()
        self.workers.setObjectName("decodeVerifyStreamWorkersSpinBox")
        self.workers.setAccessibleName(words.DECODE_WORKERS())
        self.workers.setRange(1, MAX_STREAM_WORKERS)
        self.workers.setValue(STREAM_WORKERS)
        self.workers.setPrefix(words.DECODE_READ())
        self.workers.setVisible(False)
        choose.addWidget(self.since)
        choose.addWidget(self.workers)
        choose.addStretch(1)
        layout.addLayout(choose)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("decodeVerifyProgressBar")
        self.progress_bar.setAccessibleName(words.DECODE_PROGRESS())
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        self.status_label = QLabel("")
        self.status_label.setObjectName("decodeVerifyStatusLabel")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName(words.DECODE_STATUS())
        layout.addWidget(self.status_label)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setObjectName("decodeVerifyTable")
        self.table.setAccessibleName(words.DECODE_TABLE())
        self.table.setHorizontalHeaderLabels([label() for label in _COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        remember_table_layout(
            self.table,
            getattr(window, "_session_factory", None),
            "decode-verification-findings",
            column_ids=HEADERS,
        )
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        self.start_button = self._button(
            words.DECODE_VERIFY(), "decodeVerifyStartButton", "primary", words.DECODE_VERIFY_TIP()
        )
        self.start_button.clicked.connect(self.start)
        buttons.addWidget(self.start_button)
        self.pause_button = self._button(
            words.TOOL_RUN_PAUSE(),
            "decodeVerifyPauseButton",
            "quiet",
            words.DECODE_PAUSE_TIP(),
        )
        self.pause_button.clicked.connect(self.toggle_pause)
        buttons.addWidget(self.pause_button)
        # 0.8.61: Cancel (it asks first) instead of Stop; Pause keeps the run for Continue.
        self.cancel_button = self._button(
            words.TOOL_RUN_CANCEL(),
            "decodeVerifyCancelButton",
            "quiet",
            words.DECODE_CANCEL_TIP(),
        )
        self.cancel_button.clicked.connect(self.cancel)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        self.replace_button = self._button(
            words.DECODE_REPLACE(),
            "decodeVerifyReplaceButton",
            "write",
            words.DECODE_REPLACE_TIP(),
        )
        self.replace_button.clicked.connect(self.replace_from_backup)
        buttons.addWidget(self.replace_button)
        if not embedded:
            close = self._button(
                words.CLOSE(), "decodeVerifyCloseButton", "quiet", words.DECODE_HIDE()
            )
            close.clicked.connect(self.close)
            buttons.addWidget(close)
        layout.addLayout(buttons)
        self._update_buttons()

    @staticmethod
    def _button(text: str, name: str, kind: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setProperty("kind", kind)
        button.setToolTip(tooltip)
        button.setAccessibleName(text.rstrip("…"))
        return button

    # -- the service -------------------------------------------------------------------------

    def _automation(self) -> Any:
        if self._service is None:
            self._service = self._window._create_ui_automation_service()
        return self._service

    @property
    def running(self) -> bool:
        return self._runner.busy and self._runner.phase == "verify"

    @property
    def paused(self) -> bool:
        return self._paused_run is not None or (self._token is not None and self._token.paused)

    # -- reading -----------------------------------------------------------------------------

    @property
    def writing(self) -> bool:
        return self._runner.phase == "replace"

    def refresh(self) -> None:
        """Read the summary and the list again, off the GUI thread."""

        if self._closed or self._reader.busy:
            return
        lease = getattr(self._window, "writer_lease_controller", None)
        holder = lease.tool_server_holder() if lease is not None else None
        if holder is None:
            if lease is not None and (reason := lease.unrouted_tool_reason()):
                self._on_read_failed("findings", reason)
                return
            saved, create_service = self._service, self._window._create_ui_automation_service

            def read_local(_progress: Progress) -> object:
                service = saved if saved is not None else create_service()
                return service.decode_findings(statuses=list(LISTED), limit=1_000)

            self._reader.start("findings", read_local)
            return

        route = ToolWriteRoute(lease, holder)

        changed_message = words.DECODE_WRITER_CHANGED()

        def read(_progress: Progress) -> object:
            server = route.connect_server()
            if server is None:
                raise RuntimeError(changed_message)
            return server.call(_FINDINGS, {"statuses": list(LISTED), "limit": 1_000})

        self._reader.start("findings", read)

    def _on_read(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        summary = result.get("summary")
        self._summary = summary if isinstance(summary, Mapping) else None
        self.summary_label.setText(summary_text(self._summary))
        self.show_items([dict(item) for item in result.get("items") or []])

    def _on_read_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self.summary_label.setText(words.DECODE_READ_FAILED(message=message[:300]))

    def show_items(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            findings = [str(entry.get("text") or "") for entry in item.get("findings") or []]
            status = str(item.get("status"))
            verdict = _VERDICT_NAMES.get(status)
            label = verdict() if verdict is not None else VERDICT_LABELS.get(status, status)
            if item.get("status") == "attention" and any(
                entry.get("code") == GLITCH_CODE for entry in item.get("findings") or []
            ):
                label = words.DECODE_GLITCH()  # Worth a look, not damaged.
            if item.get("header_recheck"):
                # Review T1008t: saved under an earlier header finding; the next check redoes it.
                label = f"{label} {words.DECODE_RECHECK()}"
                findings.append(str(item.get("header_recheck_note") or ""))
            cells = (
                str(item.get("path") or ""),
                label,
                "; ".join(findings) or "—",
                str(item.get("verified_at") or "")[:16].replace("T", " "),
            )
            for column, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip("\n".join([str(item.get("path") or ""), *findings]))
                self.table.setItem(row, column, cell)
        fit_table_contents(self.table)
        self._update_buttons()

    def selected_items(self) -> list[dict[str, Any]]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self._items[row] for row in rows if 0 <= row < len(self._items)]

    # -- the run -----------------------------------------------------------------------------

    def _mode_changed(self) -> None:
        self.since.setVisible(self.mode.currentData() == "not_verified_since")
        self.workers.setVisible(self.mode.currentData() == "stream_only")
        # Choosing other files starts over at the first step; the last run's summary is about
        # other files (0.9.8: it stayed).
        if self._finished:
            self.status_label.setText("")
            self.status_label.setToolTip("")
        self._finished = False
        self._update_buttons()

    def start(self) -> bool:
        """Start the check (False while one runs or after shutdown)."""

        if self._closed:
            return False
        if self._runner.busy:
            self.status_label.setText(words.DECODE_WAIT())
            return False
        if self._paused_run is not None:
            self.status_label.setText(words.DECODE_PAUSED_FIRST())
            return False
        lease = getattr(self._window, "writer_lease_controller", None)
        route = ToolWriteRoute.begin(lease, self.status_label.setText)
        if route is None:
            return False
        token = RunToken()
        mode = str(self.mode.currentData())
        since = (
            datetime(
                self.since.date().year(),
                self.since.date().month(),
                self.since.date().day(),
                tzinfo=UTC,
            ).isoformat()
            if mode == "not_verified_since"
            else None
        )
        workers = int(self.workers.value()) if mode == "stream_only" else None
        if route.holder is not None:
            arguments: dict[str, Any] = {"mode": mode}
            if since is not None:
                arguments["since"] = since
            if workers is not None:
                arguments["workers"] = workers

            changed_message = words.DECODE_NEW_CHECK()

            def run_server(progress: Progress) -> object:
                server = route.connect_server()
                if server is None:
                    raise RuntimeError(changed_message)
                return _follow_server(server, arguments, token, progress)

            return self._start_verify(run_server, token, on_server=True)

        # Review T1008k: the key the check's saved results carry, kept by its Continue.
        local: dict[str, Any] = {"mode": mode, "since": since, "run_key": uuid4().hex}
        if workers is not None:
            local["workers"] = workers
        return self._start_local(local, token, datetime.now(UTC).isoformat(), 0, None, {})

    def _start_local(
        self,
        arguments: Mapping[str, Any],
        token: RunToken,
        started_at: str,
        processed: int,
        attempted_through: str | None,
        earlier: Mapping[str, Any],
        seconds: float | None = None,
    ) -> bool:
        """Run the check in this process; a Continue passes where the paused one stopped, and
        counts the files done before the pause in its progress (review T1008g).

        Review T1008h: a Continue keeps the check's first count of files (it only grows, when
        files came in), and its time left is estimated over the whole check, with the ``seconds``
        worked before the pause. Review T1008i: it counts only the files it checked: one another
        check took meanwhile, or one now waiting for a judgement made again, is not counted as
        done; and it goes back for the files it left waiting, once they are judged. Review
        T1008j: a file counts once its result is saved, so one left waiting before the pause is
        counted once, when Continue saves it; Continue chooses from the saved results and leaves
        only the files the check failed on (``skipped``)."""

        service = self._automation()
        continuation: object | None = None
        scope = 0
        if processed or attempted_through is not None:
            from beatneat.automation.decode_verify_runs import DecodeAuditContinuation

            left = earlier.get("skipped")
            tried = earlier.get("unread")
            run = earlier.get("run")
            continuation = DecodeAuditContinuation(
                started_at,
                processed,
                attempted_through,
                skipped=tuple(str(key) for key in left) if isinstance(left, list) else (),
                unread=tuple(sorted((str(key), int(count)) for key, count in tried.items()))
                if isinstance(tried, Mapping)
                else (),
                run=run if isinstance(run, str) else None,
            )
            scope = int(earlier.get("selected") or 0)

        def run_local(progress: Progress) -> object:
            def counted(done: int, total: int, text: str) -> None:
                progress(processed + done, max(scope, processed + total), text)

            return service.audit_decodes(
                **arguments,
                is_cancelled=token.cancelled,
                progress=counted,
                **({} if continuation is None else {"continuation": continuation}),
            )

        self._local_run = (arguments, started_at, processed, earlier)
        started = self._start_verify(
            run_local, token, carried_seconds=None if continuation is None else seconds or 0.0
        )
        if not started:
            self._local_run = None
        return started

    def _start_verify(
        self,
        work: Work,
        token: RunToken,
        *,
        on_server: bool = False,
        carried_seconds: float | None = None,
    ) -> bool:
        self._token = token
        self._verify_on_server = on_server
        self._progress = ScopeProgress()
        self._progress_carried = carried_seconds
        started = self._runner.start("verify", work)
        if started:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
            self._show_verify_status(words.DECODE_CHOOSING())
            self._ticker.start()
        self._update_buttons()
        return started

    def _show_verify_status(self, text: str) -> None:
        self.status_label.setText(
            f"{words.HOME_RUNNING_SERVER()} · {text}" if self._verify_on_server else text
        )

    def toggle_pause(self) -> None:
        paused_run = self._paused_run
        if isinstance(paused_run, _PausedLocal) and not self._runner.busy:
            self._paused_run = None
            self._start_local(
                paused_run.arguments,
                RunToken(),
                paused_run.started_at,
                paused_run.processed,
                paused_run.attempted_through,
                paused_run.earlier,
                paused_run.seconds,
            )
            return
        if isinstance(paused_run, _PausedDecode) and not self._runner.busy:
            self._paused_run = None
            resume_token = RunToken()
            server_run = paused_run
            self._start_verify(
                lambda progress: _follow_server(
                    server_run.server, {}, resume_token, progress, resume_id=server_run.run_id
                ),
                resume_token,
                on_server=True,
            )
            return
        token = self._token
        if token is None or token.stopped or not self.running:
            return
        if token.paused:
            if self._verify_on_server:
                return  # Finish recording Pause before Continue can resume the run.
            token.resume()
            self._progress.resume()
        else:
            token.pause()
            self._progress.pause()
        if self._verify_on_server:
            self._show_verify_status(words.DECODE_PAUSE_DECODE())
        else:
            self._show_progress()
        self._update_buttons()

    def cancel(self) -> None:
        """0.8.61: Cancel asks first, then ends the check (or the replacement) and discards the
        run; every result so far is kept."""

        replacing = self._runner.phase == "replace"
        progress = self._progress
        if not confirm_cancel(
            self,
            words.DECODE_REPLACE_JOB() if replacing else words.TOOLS_CATALOG_DECODE_VERIFY_NAME(),
            done=progress.done if progress.started and not replacing else 0,
            total=progress.total if not replacing else None,
            unit="files",
            writes_files=replacing,
            paused=self._paused_run is not None,
        ):
            return
        self._send_cancel()

    def _send_cancel(self) -> None:
        paused_run = self._paused_run
        if isinstance(paused_run, _PausedLocal) and not self._runner.busy:
            self._paused_run = None
            self.status_label.setText(words.DECODE_CANCELLED())
        elif isinstance(paused_run, _PausedDecode) and not self._runner.busy:
            self._paused_run = None
            self._show_verify_status(words.DECODE_CANCEL_PAUSED())
            server_run = paused_run
            self._runner.start(
                "stop_paused",
                lambda _progress: server_run.server.control(server_run.run_id, "cancel"),
            )
        elif self._token is not None and self.running:
            self._token.cancel()
            self._show_verify_status(words.DECODE_CANCELLING())
        elif self._runner.phase == "replace":
            self._replace_stop.set()
        self._update_buttons()

    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if self._closed:
            return
        if phase != "verify":
            self.status_label.setText(
                words.DECODE_COUNT(detail=text, done=done, total=total) if total else text
            )
            return
        if total > 0:
            if not self._progress.started:
                carried = self._progress_carried
                if carried is None:
                    self._progress.start(total)
                else:
                    # Review T1008h: a Continue: the files done before the pause, in the seconds
                    # they took (unknown when too short to measure: then its own pace).
                    self._progress.start(
                        total, done=done, carried_seconds=carried if carried > 0 else None
                    )
            self._progress.advance(done, total)
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(done)
        self._show_progress()

    def _show_progress(self) -> None:
        if self._closed or not self.running:
            return
        if not self._progress.started or (self._token is not None and self._token.stopped):
            return
        if self._verify_on_server and self.paused:
            return
        state = "paused" if self.paused else "running"
        self._show_verify_status(
            job_progress(self._progress, "files", state, None)
            if viewing_draft()
            else job_line(self._progress, unit="files", state=state)
        )

    def _on_succeeded(self, phase: str, result: object) -> None:
        self._ticker.stop()
        if self._closed:
            return
        value = result if isinstance(result, Mapping) else {}
        if phase in {"verify", "stop_paused"}:
            discard = self._token is not None and self._token.stopped and self._token.discard
            self._token = None
            self._finished = True
            self.progress_bar.setVisible(False)
            local, self._local_run = self._local_run, None
            if isinstance(result, _PausedDecode):
                self._paused_run = result
                if discard:
                    self._send_cancel()
                    return
                self.status_label.setText(words.DECODE_PAUSED_SERVER())
            elif phase == "verify" and local is not None and value.get("paused") is True:
                # 0.8.64 (review T1008f): it paused itself; Continue goes on from there.
                arguments, started_at, before, earlier = local
                through = value.get("attempted_through")
                done = _with_earlier(earlier, value)
                worked = (
                    self._progress.elapsed_seconds()
                    if self._progress.started
                    else float(self._progress_carried or 0.0)
                )
                self._paused_run = _PausedLocal(
                    arguments,
                    started_at,
                    before + int(value.get("processed") or 0),
                    through if isinstance(through, str) else None,
                    done,
                    worked,
                )
                self.status_label.setText(result_text(done))
            elif phase == "stop_paused":
                if value.get("status") != "cancelled":
                    self._on_failed(phase, words.DECODE_SEE_ACTIVITY())
                    return
                previous = value.get("result")
                saved = previous if isinstance(previous, Mapping) else {}
                self.status_label.setText(result_text({**saved, "status": "stopped"}))
            else:
                earlier = local[3] if local is not None else {}
                self.status_label.setText(result_text(_with_earlier(earlier, value)))
            self._verify_on_server = isinstance(self._paused_run, _PausedDecode)
            self.refresh()
            shell = getattr(self._window, "shell", None)
            if shell is not None and hasattr(shell, "mark_home_stale"):
                shell.mark_home_stale()
        elif phase == "replace_preview" and isinstance(result, ToolWritePreview):
            self._confirm_replace(result)
        elif phase == "replace":
            from beatneat.ui import lossless_repair_flow

            self.status_label.setText(
                lossless_repair_flow.outcome_text("backup_replacement", dict(value))
            )
            self.refresh()
        self._update_buttons()

    def _on_failed(self, phase: str, message: str) -> None:
        self._ticker.stop()
        if self._closed:
            return
        self._token = None
        self._local_run = None
        on_server, self._verify_on_server = self._verify_on_server, False
        self._finished = self._finished or phase == "verify"
        self.progress_bar.setVisible(False)
        prefix = {
            "verify": (words.DECODE_SERVER_FAILED() if on_server else words.DECODE_ENDED()),
            "stop_paused": words.DECODE_CANCEL_FAILED(),
            "replace_preview": words.DECODE_PREVIEW_FAILED(),
            "replace": words.DECODE_REPLACE_ENDED(),
        }.get(phase, words.DECODE_OTHER_ENDED())
        self.status_label.setText(f"{prefix}: {message[:300]}")
        self.refresh()
        self._update_buttons()

    # -- Replace from backup -----------------------------------------------------------------

    def _replaceable(self) -> list[dict[str, Any]]:
        return [
            item
            for item in self.selected_items()
            if item.get("status") in {"damaged", "undecodable"}
            and PureWindowsPath(str(item.get("path") or "")).suffix.casefold() in REPLACEABLE
        ]

    def replace_from_backup(self) -> None:
        files = self._replaceable()
        controller = getattr(self._window, "writer_lease_controller", None)
        if self._closed:
            return
        if report_blocker(
            words.DECODE_WAIT_COMPARE() if self._runner.busy else "",
            self.status_label.setText,
        ):
            return
        if self._paused_run is not None:
            self.status_label.setText(words.DECODE_PAUSED_FIRST())
            return
        if not files:
            self.status_label.setText(words.DECODE_CHOOSE())
            return
        route = ToolWriteRoute.begin(controller, self.status_label.setText)
        if route is None:
            return
        paths = [Path(str(item["path"])) for item in files][:256]
        local = self._automation()
        self.status_label.setText(words.DECODE_COMPARING(n=len(paths)))
        self._runner.start(
            "replace_preview",
            lambda _progress: route.preview(
                local, lambda service: service.preview_backup_replacement(paths)
            ),
        )
        self._update_buttons()

    def _confirm_replace(self, prepared: ToolWritePreview) -> None:
        if self._embedded and not self.isVisible():
            self.status_label.setText(words.DECODE_RETURN())
            return
        from beatneat.ui import lossless_repair_flow
        from beatneat.ui.write_confirmation import confirm_write

        preview = prepared.data
        ready = [item for item in preview.get("items") or [] if item.get("status") == "ready"]
        if not ready or not preview.get("confirmation_id"):
            action = lossless_repair_flow.ACTIONS["backup_replacement"]
            self.status_label.setText(action.nothing)
            self.status_label.setToolTip(
                "\n".join(lossless_repair_flow.left_out(preview.get("items") or []))
            )
            return
        if not confirm_write(
            self, lossless_repair_flow.confirmation("backup_replacement", preview)
        ):
            self.status_label.setText(words.DECODE_REPLACE_CANCELLED())
            return
        if not prepared.route.allows_apply(self.status_label.setText):
            return
        paths = [Path(str(item["path"])) for item in ready]
        confirmation = str(preview["confirmation_id"])
        stop = self._replace_stop
        stop.clear()

        def work(progress: Callable[..., None]) -> object:
            return prepared.service.execute_backup_replacement(
                paths,
                confirmation_id=confirmation,
                is_cancelled=stop.is_set,
                progress=lambda done, total, text: progress(done, total, text),
            )

        self.status_label.setText(words.DECODE_REPLACING(n=len(paths)))
        self._runner.start("replace", work)

    # -- state -------------------------------------------------------------------------------

    def _update_buttons(self) -> None:
        busy = self._runner.busy
        running = self.running
        paused_run = self._paused_run is not None
        # 0.9.8: a paused check is still on Run (it showed Results).
        step = (
            STEP_RUN if running or paused_run else STEP_RESULTS if self._finished else STEP_CHOOSE
        )
        if step != self.steps.current:
            self.steps.set_current(step)
        ready = not busy and not paused_run
        stopping = self._token is not None and self._token.stopped
        pausing = running and self._verify_on_server and self.paused
        self.start_button.setEnabled(ready and not self._closed)
        self.mode.setEnabled(ready)
        self.since.setEnabled(ready)
        self.workers.setEnabled(ready)
        self.pause_button.setEnabled(paused_run or (running and not pausing and not stopping))
        pause_text = (
            words.DECODE_PAUSING()
            if pausing
            else (words.TOOL_RUN_CONTINUE() if self.paused else words.TOOL_RUN_PAUSE())
        )
        self.pause_button.setText(pause_text)
        self.pause_button.setAccessibleName(pause_text.rstrip("…"))
        self.cancel_button.setEnabled(
            paused_run or (running and not stopping) or self._runner.phase == "replace"
        )
        self.replace_button.setEnabled(ready and bool(self._replaceable()))
        # 0.8.64: no number. The run also takes changed files and files due to be checked again,
        # which the summary does not count (review T1008d); counting them takes a whole selection.
        self.start_button.setText(words.DECODE_VERIFYING() if running else words.DECODE_VERIFY())

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._runner.busy:
            self.refresh()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Closing hides the window; a running check goes on (see the module)."""

        event.accept()

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self._embedded:
                event.ignore()
            else:
                self.close()
            return
        super().keyPressEvent(event)

    def shutdown(self) -> None:
        """The main window is closing: end the check (a server run pauses, keeping its
        progress for Continue); later results go nowhere."""

        self._closed = True
        if self._token is not None:
            self._token.stop()
        self._paused_run = None
        self._local_run = None
        self._replace_stop.set()
        self._ticker.stop()
        self._runner.discard()
        self._reader.discard()
        self.hide()
        if not self._runner.busy:
            service, self._service = self._service, None
            close = getattr(service, "close", None)
            if callable(close):
                close()


__all__ = [
    "HEADERS",
    "INTRO",
    "MODES",
    "DecodeVerifyDialog",
    "RunToken",
    "result_text",
    "summary_text",
]
