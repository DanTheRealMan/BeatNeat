"""The Full decode check page (0.8.37 part RP; the redesigned page of 0.9.9).

Tools > Audio files > Full decode check and Home's "files failed the full decode check" line open
it. It runs ``library.decode_verify.audit`` to read audio and store the verification results, and
lists what it found (``library.decode_verify.findings``):

* **Scope**: how far the Library is verified, and four cards for which files a check takes: the
  files not verified yet (the default: only new and changed files), also those not verified since
  a date, every file again, or the quick glitch check of MP3s, which decodes nothing;
* **Check** starts the run; **Pause** holds it before the next file and **Continue** goes on;
  **Cancel** (0.8.61; it asks first) ends it and discards the run, keeping every result so far
  (the next check takes the rest). The progress line says "X of Y files done · N%" and the time
  left, paused time excluded (``application/job_progress``);
* **Review**: the damaged, undecodable and worth-a-look files with what the decode found, in
  plain words, a chip for each verdict, and the selected file in full beside them;
* **Replace from backup…** previews and runs ``audio.replace_from_backup`` for the selected
  damaged MP3 and FLAC files (the lossless repair's confirmation). **Undo** then puts the
  originals back from the same receipts as Activity's Undo.

Reads and runs use the desktop writer or the verified local automation writer. Both run off the
GUI thread (``TaskRunner``). The server records Pause, Continue and Cancel on the same durable
run. Leaving the page hides it; a running check goes on. ``shutdown`` (the main window's close)
pauses it (a server run keeps its progress for Continue).

The check changes no file. Replace from backup has its own confirmation and Undo. It stores
its results, and Replace writes files: a window that only reads asks at the click whether to
switch to writing (``ToolShell.on_write``).
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from itertools import batched
from ntpath import basename
from pathlib import Path, PureWindowsPath
from typing import Any, Final, Literal, NamedTuple
from uuid import uuid4

from PySide6.QtCore import QDate, QItemSelection, QItemSelectionModel, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QHeaderView,
    QLabel,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.automation.decode_verify_runs import AUDIO_SUFFIXES
from beatneat.automation.desktop_server import DesktopServer
from beatneat.db.batch_history import BatchTiming, timing
from beatneat.db.decode_verify_repository import without_result
from beatneat.domain.decode_verify import GLITCH_CODE, STREAM_UNCHECKED_CODE, VERDICT_LABELS
from beatneat.messages import Catalog, Message, display_time, using_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.activity_jobs import job_progress
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.service_task import Progress, TaskRunner, Work
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_common import plural
from beatneat.ui.tool_damage import repair_note
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_model import Why
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_server_service import NoAnswer, ToolWritePreview, ToolWriteRoute
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_COLUMNS: Final = (
    words.DECODE_FILE,
    words.DECODE_VERDICT,
    words.DECODE_FINDINGS,
    words.DECODE_CHECKED,
)
# Layout keys: the columns' first names, whatever the header or its language says.
FINDINGS: Final = "What the decode found"
HEADERS: Final = ("File", "Verdict", FINDINGS, "Verified")
# The mode of the run, its card's title and what it covers.
_CHOICES: Final = (
    ("missing", words.DECODE_CHOICE_MISSING, words.DECODE_CHOICE_MISSING_NOTE),
    ("not_verified_since", words.DECODE_CHOICE_SINCE, words.DECODE_CHOICE_SINCE_NOTE),
    ("all", words.DECODE_ALL, words.DECODE_ALL_BRIEF),
    ("stream_only", words.DECODE_CHOICE_STREAM, words.DECODE_CHOICE_STREAM_NOTE),
)
_CHOICE_TITLES: Final = {value: title for value, title, _note in _CHOICES}
_GLITCH: Final = "glitch"
_VERDICT_NAMES: Final = {
    "skipped": words.DECODE_NOT_READ,
    "verified": words.DECODE_VERIFIED,
    "attention": words.DECODE_ATTENTION,
    _GLITCH: words.DECODE_GLITCH,
    "damaged": words.DECODE_DAMAGED,
    "undecodable": words.DECODE_UNDECODABLE,
    "decoder_missing": words.DECODE_DECODER_MISSING,
}
_VERDICT_CHIPS: Final = (
    ("", words.DECODE_CHIP_ALL, words.DECODE_CHIP_ALL_TIP),
    ("damaged", words.DECODE_DAMAGED, words.DECODE_CHIP_DAMAGED_TIP),
    ("undecodable", words.DECODE_UNDECODABLE, words.DECODE_CHIP_UNDECODABLE_TIP),
    (_GLITCH, words.DECODE_GLITCH, words.DECODE_CHIP_GLITCH_TIP),
    ("attention", words.DECODE_ATTENTION, words.DECODE_CHIP_ATTENTION_TIP),
)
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
# The full check's states of a file without a new result.
_NOT_CHECKED: Final = (
    "unavailable",
    "changed_during_verification",
    "not_completed",
    "kept_earlier_result",
)
# The files in a row that could not be read which pause it on a share that answers
# (automation/decode_verify_runs.MAX_UNREAD_IN_A_ROW).
_UNREAD_IN_A_ROW: Final = 8
LISTED: Final = ("damaged", "undecodable", "attention")
_DAMAGE: Final = ("damaged", "undecodable")
# Review T1008t: the Verdict of a saved result judged with an earlier header finding.
HEADER_RECHECK_SUFFIX: Final = words.DECODE_RECHECK.text
# Review T1008q: the states of saved results a run's totals give per file (a decode's verdicts, or
# the glitch check alone's walk states); a part's other states are its files without a result.
_VERDICTS: Final = frozenset({*VERDICT_LABELS, "decoded_not_fully_checked"})
_SAVED_WALK_STATES: Final = frozenset({"checked", *_NOT_WHOLE})
# 0.9.9: why a file has no whole result, for the reasons a sentence of the result names
# (``_left_states``); any other one is counted as "others", so none is ever silent.
_UNSAVED: Final = ("not_saved", "superseded", "needs_scan")
_LEFT_OUT: Final = ("in_part", "to_do", "not_found", "scan_errors")
_KNOWN_REASONS: Final = frozenset({*_UNSAVED, *_LEFT_OUT, *_NOT_CHECKED})
_KNOWN_WALK_REASONS: Final = frozenset({*_UNSAVED, *_LEFT_OUT, *_NOT_READ, "waiting"})
REPLACEABLE: Final = frozenset({".mp3", ".flac"})
# The files one replacement takes (the preview's own limit), and the reasons a card lists.
MAX_REPLACED: Final = 256
_LINES: Final = 3
# The steps that write files.
_WRITES: Final = frozenset({"replace", "undo"})
# Those, and the comparison before a replacement: each can be cancelled between two files.
_STEPS: Final = _WRITES | {"replace_preview"}
# What the page says of its last step: the words, their tone, and whether Activity has more.
_Said = tuple[str, Tone, bool]
# How a check ended: before its last file, with files left out, with every file checked, or
# without a file to check.
_Ended = Literal["early", "part", "whole", "none"]
REFRESH_MS: Final = 1_000
_AUDIT: Final = "library.decode_verify.audit"
_FINDINGS: Final = "library.decode_verify.findings"
_JOURNAL: Final = "audio.lossless_repairs.journal"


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


def _left_states(result: Mapping[str, Any]) -> dict[str, int]:
    """0.9.9: how many files of a check have no whole result, by the reason ("others" for a
    reason nobody named): what the scan left out, what could not be read or saved, what was
    checked only in part, and what the check never reached. Empty: every file was checked."""

    result = _cumulative(result)
    statuses = result.get("by_status")
    counts = {
        str(state): int(count or 0)
        for state, count in (statuses if isinstance(statuses, Mapping) else {}).items()
    }
    stream = result.get("mode") == "stream_only"
    saved = _SAVED_WALK_STATES if stream else _VERDICTS - {"decoder_missing"}
    left = {state: count for state, count in counts.items() if state not in saved}
    reached = int(result.get("stored") or 0) + sum(left.values())
    if stream:
        left["in_part"] = sum(counts.get(state, 0) for state in _NOT_WHOLE)
        left["waiting"] = int(result.get("waiting_for_full_check") or 0)
    else:
        left["in_part"] = int(result.get("not_fully_checked") or 0)
    left["to_do"] = to_do = int(result.get("still_to_do") or 0)
    for state in ("not_found", "scan_errors"):
        left[state] = int(result.get(state) or 0)
    # Named files outside the Library; one the scan did not find is counted above, and one that
    # is gone (``db/left_out_files.py``) is nothing left to check.
    named = int(result.get("not_current_inventory") or 0)
    left["not_current_inventory"] = max(0, named - left["not_found"] - _int(result, "gone"))
    known = _KNOWN_WALK_REASONS if stream else _KNOWN_REASONS
    left["others"] = sum(left.pop(state) for state in [*left] if state not in known)
    left["others"] += max(0, _in_run(result) - reached - to_do)
    return {state: count for state, count in left.items() if count}


def unchecked_files(result: Mapping[str, Any]) -> int:
    """How many files of a check have no whole result (:func:`_left_states`)."""

    return sum(_left_states(result).values())


def checked_all(result: Mapping[str, Any]) -> bool:
    """0.9.9: whether a check ended by itself with a whole result for every file it was to
    check. Only then may the page say that there is nothing, or show a green card."""

    if result.get("status") != "completed" or unchecked_files(result):
        return False
    if result.get("mode") == "stream_only":
        # Without an MP3 to read it proved nothing: others may still wait for a decode.
        return bool(_in_run(result))
    return bool(_in_run(result) or int(result.get("in_scope") or 0))


def _left_out_text(result: Mapping[str, Any]) -> str:
    """The files of a check that no other sentence of its result names, each part with a space
    before it ("" when every one is named)."""

    left = _left_states(result)
    text = ""
    for state, message in (
        ("others", words.DECODE_LEFT_OTHERS),
        ("scan_errors", words.DECODE_LEFT_SCAN_ERRORS),
        ("not_found", words.DECODE_LEFT_NOT_FOUND),
    ):
        if count := left.get(state):
            text += " " + message(n=count)
    if gone := _int(result, "gone"):
        text += " " + words.TAGS_GONE(n=gone)
    return text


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
        done = (
            words.DECODE_RESULT_STREAM_SAVED(n=stored, detail=said)
            if stored
            # 0.9.9: before the first one, nobody knows whether one plays with glitches.
            else words.DECODE_RESULT_STREAM_MISSING().removesuffix(".")
        )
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
        # 0.9.9: this check takes only the MP3s decoded before; whether every MP3 of the Library
        # was checked is not known here (the line about the Library counts them).
        text = words.DECODE_RESULT_NO_STREAM()
    elif not stored and not _unsaved(counts) and _changed(result):
        # Review T1008s: every walk of the run is of bytes no longer on disk (the step says why).
        text = words.DECODE_RESULT_STREAM_OLD()
    elif not stored:
        text = words.DECODE_RESULT_STREAM_MISSING()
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
    return text + _left_out_text(result)


def _changed(result: Mapping[str, Any]) -> int:
    """Review T1008s: the files of the run whose saved result is no longer of their bytes."""

    totals = result.get("run_totals")
    return int(totals.get("changed") or 0) if isinstance(totals, Mapping) else 0


def _unsaved(counts: Mapping[str, Any]) -> int:
    """Review T1008j: the files measured whose result was not saved."""

    return sum(int(counts.get(state) or 0) for state in _UNSAVED)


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
        text = words.DECODE_CANCELLED_AFTER(n=done)
    elif result.get("share_not_answering"):
        # Review T1008r: the check of the run's credits on disk met a share that did not answer.
        text = words.DECODE_RESULT_NOT_ANSWERING() + " " + words.DECODE_RESULT_SO_FAR(n=done)
    elif not _in_run(result):
        text = _nothing_to_check(result)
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
    text += _left_out_text(result)
    if (note := result.get("scan_error_note")) and not _int(result, "scan_errors"):
        text += f" {note}"
    return text + _limit_text(result) + words.INTEGRITY_RECHECK_UNCHANGED()


def _nothing_to_check(result: Mapping[str, Any]) -> str:
    """The result of a check that found no file to read. 0.9.9: "every file" only when no file
    of the Library was left out."""

    if "in_scope" in result and not _int(result, "in_scope"):
        return words.DECODE_NO_FILES()
    if _int(result, "not_found") or _int(result, "scan_errors"):
        return words.DECODE_CURRENT_FOUND()
    return words.DECODE_RESULT_CURRENT()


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

    @property
    def discard_requested(self) -> bool:
        """0.9.9: whether the server's run is cancelled, not paused (``server_control``)."""

        return self.discard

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


def coverage_text(summary: Mapping[str, Any] | None) -> str:
    """How far the Library is verified, above the choice of files; the chips above the list
    count what was found: "Verified 120,345 of 147,907 files · 4,210 changed since verified ·
    last check today 22:10"."""

    if not summary:
        return words.DECODE_RESULT_LOADING()
    parts = [
        words.DECODE_RESULT_VERIFIED(
            done=_int(summary, "verified_current"), total=_int(summary, "in_scope")
        )
    ]
    if unchecked := _int(summary, "not_fully_checked"):
        parts.append(words.DECODE_RESULT_PARTIAL(count=unchecked))
    if changed := _int(summary, "changed_since_verified"):
        parts.append(words.DECODE_RESULT_CHANGED(count=changed))
    if never := _int(summary, "never_verified"):
        parts.append(words.DECODE_NEVER(n=never))
    # 0.9.9: the files outside those counts, which no check opens.
    if errors := _int(summary, "scan_errors"):
        parts.append(words.DECODE_SCAN_ERRORS(n=errors))
    if away := _int(summary, "not_found"):
        parts.append(words.DECODE_NOT_FOUND(n=away))
    glitches = summary.get("glitch_check")
    if isinstance(glitches, Mapping) and _int(glitches, "checked") < _int(glitches, "mp3"):
        parts.append(
            words.DECODE_RESULT_COVERAGE(
                done=_int(glitches, "checked"), total=_int(glitches, "mp3")
            )
        )
    if when := _when(summary.get("newest_verified_at")):
        parts.append(words.DECODE_LAST(when=when))
    if gone := _int(summary, "gone"):
        parts.append(words.TAGS_GONE(n=gone).rstrip("."))
    return " · ".join(parts)


def _when(value: object, *, capital: bool = False) -> str:
    """ "today 22:10" for a saved time (UTC), in local time; "" without one."""

    if not isinstance(value, str) or not value:
        return ""
    from beatneat.ui.home_workspace import format_when

    try:
        return format_when(datetime.fromisoformat(value), capital=capital)
    except ValueError:
        return value[:16].replace("T", " ")


class _Moments:
    """The times of one list, in ``_when``'s words. A list has many times and few days, so each
    day and each minute of the clock is written once."""

    def __init__(self) -> None:
        self._days: dict[date, str] = {}
        self._clock: dict[tuple[int, int], str] = {}

    def text(self, value: object) -> str:
        try:
            read = datetime.fromisoformat(str(value))
        except ValueError:
            return _when(value, capital=True)
        local = (read if read.tzinfo is not None else read.replace(tzinfo=UTC)).astimezone()
        minute = (local.hour, local.minute)
        clock = self._clock.get(minute)
        if clock is None:
            clock = self._clock[minute] = display_time(local)
        day = self._days.get(local.date())
        if day is None:
            whole = _when(local.isoformat(), capital=True)
            day = self._days[local.date()] = whole.removesuffix(clock)
        return day + clock


def _kind(item: Mapping[str, Any]) -> str:
    """The chip a file belongs to: its verdict, with the glitches apart (they are no damage)."""

    status = str(item.get("status") or "")
    if status == "attention" and any(
        entry.get("code") == GLITCH_CODE for entry in item.get("findings") or []
    ):
        return _GLITCH
    return status


def _verdict(item: Mapping[str, Any], kind: str) -> str:
    name = _VERDICT_NAMES.get(kind)
    label = name() if name is not None else VERDICT_LABELS.get(kind, kind)
    # Review T1008t: saved under an earlier header finding; the next check redoes it.
    return f"{label} {words.DECODE_RECHECK()}" if item.get("header_recheck") else label


def _findings(item: Mapping[str, Any]) -> list[str]:
    found = [
        words.DECODE_PARTIAL_GLITCH()
        if entry.get("code") == STREAM_UNCHECKED_CODE and "frame" in str(entry.get("text"))
        else words.SOUND_REPAIR_LENGTH()
        if entry.get("code") == "decoded_short" and item.get("repair_length")
        else str(entry.get("text") or "")
        for entry in item.get("findings") or []
    ]
    if item.get("header_recheck"):
        found.append(str(item.get("header_recheck_note") or ""))
    return [audio_problem(text) for text in found if text]


def _can_replace(item: Mapping[str, Any]) -> bool:
    suffix = PureWindowsPath(str(item.get("path") or "")).suffix.casefold()
    return (
        not (item.get("repair_length") or item.get("repairs"))
        and item.get("status") in _DAMAGE
        and suffix in REPLACEABLE
    )


def _why(item: Mapping[str, Any]) -> Why:
    """The selected file in full, and what can be done about it."""

    path, kind = str(item.get("path") or ""), _kind(item)
    if item.get("repair_length"):
        note = words.DECODE_TRY_REPAIR()
    elif item.get("repairs"):
        note = repair_note(item["repairs"])
    elif kind in _DAMAGE:
        note = words.DECODE_CAN_REPLACE() if _can_replace(item) else words.DECODE_CANNOT_REPLACE()
        if "repairs" in item:
            note = words.CHECK_BACKUP() + " " + note
    else:
        note = next((tip() for value, _text, tip in _VERDICT_CHIPS if value == kind), "")
    return Why(
        title=PureWindowsPath(path).name,
        path=path,
        text="\n".join(_findings(item)),
        facts=(
            (words.DECODE_VERDICT(), _verdict(item, kind)),
            (words.DECODE_CHECKED(), _when(item.get("verified_at"), capital=True)),
        ),
        note=note,
    )


def _with_repairs(
    result: object, check: Callable[[list[Path]], Mapping[str, tuple[str, ...]]] | None
) -> object:
    """A short decode alone cannot distinguish lost sound from a wrong playing time."""
    if not isinstance(result, Mapping) or check is None:
        return result
    items = [dict(item) for item in result.get("items") or ()]
    short = [
        Path(item["path"]) for item in items if item.get("path") and item.get("status") in _DAMAGE
    ]
    if short:
        repairs = check(short)
        for item in items:
            if item.get("path") and item.get("status") in _DAMAGE:
                kinds = repairs.get(str(Path(item["path"])), ("unavailable",))
                item["repairs"] = kinds
                item["repair_length"] = "duration_header" in kinds
    return {**result, "items": items}


def _read_findings(read: Callable[[list[str]], Any]) -> object:
    """The summary and the files with findings, from ``read(verdicts)``. One read gives the first
    1,000 files by path: when there are more, the damaged ones are read by themselves and come
    first, so the files that need a repair never hide behind the ones that need a listen."""

    result = read(list(LISTED))
    if not isinstance(result, Mapping):
        return result
    items = list(result.get("items") or [])
    if _int(result, "total") <= len(items):
        return result
    harmed = read(list(_DAMAGE))
    first = list(harmed.get("items") or []) if isinstance(harmed, Mapping) else []
    known = {str(item.get("path")) for item in first}
    rest = [
        item
        for item in items
        if item.get("status") not in _DAMAGE and str(item.get("path")) not in known
    ]
    return {**result, "items": [*first, *rest]}


def _skipped(path: Path, reason: str) -> dict[str, Any]:
    if path.suffix.lower() not in AUDIO_SUFFIXES:
        reason = words.DECODE_UNSUPPORTED()
    return dict(path=str(path), status="skipped", findings=[dict(text=reason)])


def _selected_findings(
    read: Callable[[list[str], tuple[Path, ...]], Any],
    paths: tuple[Path, ...],
    failed: Mapping[Path, str],
    started: datetime,
) -> dict[str, Any]:
    """Fetch one bounded page per batch, preserving selection order and the first summary."""
    found: dict[Path, dict[str, Any]] = {}
    summary = None
    for index, batch in enumerate(batched(paths, 1_000)):
        wanted = set(batch)
        page = read(list(VERDICT_LABELS), batch)
        if index == 0:
            summary = page.get("summary")
        items = page.get("items") or []
        for item in items:
            path = Path(item["path"])
            if path in wanted and path not in failed and path.suffix.lower() in AUDIO_SUFFIXES:
                # Findings also include prior runs. A skipped or cancelled song can
                # still have an old result, which must not enable replacement here.
                try:
                    fresh = datetime.fromisoformat(str(item.get("verified_at"))) >= started
                except (TypeError, ValueError):
                    fresh = False
                if fresh:
                    found[path] = dict(item)
    for path in paths:
        if path not in found:
            found[path] = _skipped(path, failed.get(path) or words.DECODE_NO_RESULT())
    return {
        "summary": summary,
        "items": [found[p] for p in paths if p in found],
        "total": len(found),
    }


def _with_undone(result: object, run_id: str | None, journal: Callable[[str], Any]) -> object:
    """``result`` with the replacements of ``run_id`` that are undone by now (in Activity, or by
    another program), read from ``journal``: they aren't offered here again."""

    if run_id is None or not isinstance(result, Mapping):
        return result
    entries = journal(run_id).get("entries") or []
    undone = {str(entry.get("id")) for entry in entries if entry.get("state") == "UNDONE"}
    return {**result, "undone": undone}


class _Row(NamedTuple):
    """A file of the list: its record, its chip, its cells and what each cell says on hover."""

    item: dict[str, Any]
    kind: str
    cells: tuple[str, ...]
    tip: str


def _rows(items: Sequence[dict[str, Any]]) -> list[_Row]:
    moments, rows = _Moments(), []
    for item in items:
        path, kind, findings = str(item.get("path") or ""), _kind(item), _findings(item)
        cells = (
            basename(path),
            _verdict(item, kind),
            "; ".join(findings) or "—",
            moments.text(item.get("verified_at")),
        )
        rows.append(_Row(item, kind, cells, "\n".join([path, *findings])))
    return rows


@dataclass(frozen=True, slots=True)
class _Receipt:
    """A replacement this page made: what its Undo puts back."""

    repair_id: str
    path: str


def _undo_spec(receipts: Sequence[_Receipt]) -> WriteConfirmationSpec:
    title = words.DECODE_UNDO_TITLE(n=len(receipts))
    return WriteConfirmationSpec(
        title=title,
        summary=words.DECODE_UNDO_SUMMARY(),
        rows=tuple(
            ChangeRow(
                PureWindowsPath(receipt.path).name,
                words.DECODE_UNDO_FIELD(),
                words.DECODE_UNDO_NOW(),
                words.DECODE_UNDO_AFTER(),
                receipt.path,
            )
            for receipt in receipts
        ),
        steps=(
            words.DECODE_UNDO_CHECK(),
            words.DECODE_UNDO_RESTORE(),
            words.DECODE_UNDO_RECORD(),
        ),
        confirm_label=title,
    )


def _errors(entries: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Why files of a finished step were left as they were, one line each."""

    return tuple(
        (
            f"{PureWindowsPath(str(item.get('path') or '')).name}: "
            f"{audio_problem(str(item['error']))}"
        ).removeprefix(": ")
        for item in entries
        if item.get("error")
    )


def _with_lines(text: str, lines: Sequence[str]) -> str:
    """``text`` with the first few ``lines`` under it, and how many more there are."""

    more = len(lines) - _LINES
    shown = [text, *lines[:_LINES]]
    return "\n".join([*shown, words.DECODE_LEFT_OUT_MORE(n=more)] if more > 0 else shown)


class DecodeVerifyPage(ToolShell):
    """The Full decode check page (see the module)."""

    # "View in Activity" beside a finished replacement or Undo.
    activity_requested = Signal()
    repair_requested = Signal(object)

    def __init__(self, window: Any) -> None:
        super().__init__(
            words.TOOLS_CATALOG_DECODE_VERIFY_NAME(),
            "audio-integrity",
            description=words.DECODE_SUBTITLE(),
            # The check changes no file. Its one repair asks by itself, below.
            touches=PAGE_TOUCHES["decode_verify"],
            actions=True,
            writing=lambda: self._runner.phase in _WRITES,
            running=lambda: self._runner.busy,
        )
        self.header.touches.set_tip("files", words.DECODE_READS_TIP())
        # The check stores its results, and Replace writes files: both need writing.
        self.check_writes = True
        self._selection: tuple[Path, ...] = ()
        self._selection_count = 0
        self._eligible: int | None = None
        self._selection_started: datetime | None = None
        self._pending_result: Mapping[str, Any] | None = None
        self._failures: dict[Path, str] = {}
        self._window = window
        self._service: Any = None
        self._closed = False
        self._token: RunToken | None = None
        self._paused_run: _PausedDecode | _PausedLocal | None = None
        # 0.8.64: the choices, start and files done before of the check running in this window.
        self._local_run: tuple[Mapping[str, Any], str, int, Mapping[str, Any]] | None = None
        # Review T1008h: a Continue's seconds worked before the pause (None: a new check).
        self._progress_carried: float | None = None
        self._verify_on_server = False
        self.last_batch: BatchTiming | None = None
        self._stream_only = False  # what the running or paused check reads
        self._rows: list[_Row] = []
        self._total = 0  # the files with findings; the list can hold fewer
        self._shown: list[_Row] = []
        self._summary: Mapping[str, Any] | None = None
        self._progress = ScopeProgress()
        self._finished = False
        # 0.9.9: how the last check ended (``_show_steps``), the files it left without a whole
        # result, and whether the list was read again since.
        self._ended: _Ended = "early"
        self._left = 0
        self._listed = False
        # The stop of the running comparison, replacement or Undo.
        self._step = RunToken()
        # 0.9.9: the replacements of this page, which its Undo puts back.
        self._receipts: tuple[_Receipt, ...] = ()
        self._replace_run: str | None = None  # the run they came from
        self._replaced_text = ""  # what the page said about it
        # What the page says about its last step (``_say``), and what the card shows of it.
        self.status_text = ""
        self._said: _Said = ("", "neutral", False)
        self._card_shown = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(lambda _busy: self._update())
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._on_read)
        self._reader.failed.connect(self._on_read_failed)
        self._reader.busy_changed.connect(self.focus_later)
        self._ticker = QTimer(self)
        self._ticker.setInterval(REFRESH_MS)
        self._ticker.timeout.connect(self._show_progress)
        self._build_scope()
        self._build_run()
        self._build_results()
        self._show_summary(None)
        self._update()

    def open_selection(self, paths: Sequence[Path], count: int) -> None:
        """A new invocation snapshots the selection. Never retarget an active or paused run."""
        if self._runner.busy or self._paused_run is not None or self._closed:
            return
        if paths or self._selection:
            # Activity retains Undo for the previous scope.
            self._receipts = ()
        self._selection = tuple(dict.fromkeys(paths))
        self._selection_count = max(count, len(paths))
        choices = [ScopeChoice(value, title(), note()) for value, title, note in _CHOICES]
        if self._selection_count:
            choices.insert(
                0,
                ScopeChoice(
                    "selected", self._selection_title(), words.INTEGRITY_CHECK_SELECTED_NOTE()
                ),
            )
        self.mode.set_choices(choices)
        self.mode.set_value(choices[0].value)
        self._show_summary(self._summary)
        if len(self._selection) != self._selection_count:
            self._refused(words.DECODE_NO_RESULT())

    def _selection_title(self) -> str:
        return words.LIBRARY_SCOPE_NAMED(count=self._selection_count)

    def _valid_selection(self) -> bool:
        return self.mode.value() != "selected" or (
            bool(self._eligible)
            and self._pending_result is None
            and len(self._selection) == self._selection_count
            and any(path.suffix.lower() in AUDIO_SUFFIXES for path in self._selection)
        )

    def _build_scope(self) -> None:
        self.coverage = CoverageLine()
        self.coverage.setObjectName("decodeVerifySummaryLabel")
        self.mode = ScopeCards(
            [ScopeChoice(value, title(), note()) for value, title, note in _CHOICES]
        )
        self.mode.setAccessibleName(words.DECODE_SCOPE())
        self.mode.set_value("missing")
        self.mode.changed.connect(lambda _value: self._mode_changed())
        self._mode_options = QWidget()
        self._mode_options.setObjectName("decodeVerifyOptions")
        row = WrappingRowLayout(self._mode_options)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._since_label = QLabel(words.DECODE_SINCE_LABEL())
        row.addWidget(self._since_label)
        self.since = QDateEdit()
        self._since_label.setBuddy(self.since)
        self.since.setObjectName("decodeVerifySinceDateEdit")
        self.since.setAccessibleName(words.DECODE_DATE())
        self.since.setCalendarPopup(True)
        self.since.setDisplayFormat("yyyy-MM-dd")
        self.since.setDate(QDate.currentDate().addMonths(-6))
        self.since.dateChanged.connect(self._since_changed)
        row.addWidget(self.since)
        # 0.8.64: the files the glitch check alone reads at once (gentle on a network share).
        self.workers = QSpinBox()
        self.workers.setObjectName("decodeVerifyStreamWorkersSpinBox")
        self.workers.setAccessibleName(words.DECODE_WORKERS())
        self.workers.setRange(1, MAX_STREAM_WORKERS)
        self.workers.setValue(STREAM_WORKERS)
        self.workers.setPrefix(words.DECODE_READ())
        row.addWidget(self.workers)
        self.add_scope(self.coverage, self.mode, self._mode_options)

    def _build_run(self) -> None:
        self.start_button = self.summary.check_button
        self.start_button.setToolTip(words.DECODE_CHECK_TIP())
        self.on_write(self.start_button, "check files for damage", self.start, targets=self._chosen)
        line = self.run_line
        self.progress_bar = line.progress_bar
        self.progress_bar.setAccessibleName(words.DECODE_PROGRESS())
        line.progress_label.setAccessibleName(words.DECODE_STATUS())
        self.pause_button = line.pause_button
        self.pause_button.setToolTip(words.DECODE_PAUSE_TIP())
        self.pause_button.clicked.connect(self.toggle_pause)
        self.continue_button = line.continue_button
        self.continue_button.clicked.connect(self.toggle_pause)
        # 0.8.61: Cancel (it asks first) instead of Stop; Pause keeps the run for Continue.
        self.cancel_button = line.cancel_button
        self.cancel_button.clicked.connect(self.cancel)

    def _build_results(self) -> None:
        self.chips = CountChips(
            [CountChip(value, text(), tip()) for value, text, tip in _VERDICT_CHIPS]
        )
        self.chips.chosen.connect(lambda _value: self._fill())
        self.list_note = QLabel()
        self.list_note.setObjectName("toolPageScopeNote")
        self.list_note.setWordWrap(True)
        self.add_filters(self.chips, self.list_note)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setObjectName("decodeVerifyTable")
        self.table.setAccessibleName(words.DECODE_TABLE())
        self.table.setHorizontalHeaderLabels([label() for label in _COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        # What was found takes the room that is left: the date stays in view.
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(HEADERS.index(FINDINGS), QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._selected)
        remember_table_layout(
            self.table,
            getattr(self._window, "_session_factory", None),
            "decode-verification-findings",
            column_ids=HEADERS,
        )
        self.set_body(self.table)
        self.why = WhyInspector()
        self.set_inspector(self.why)
        # The one repair of this page: it takes the audio of a cleaner backup copy.
        self.bar.set_reading(False)
        self.replace_button = self.bar.apply_button
        self.on_write(
            self.replace_button,
            "replace audio from a backup copy",
            self.replace_from_backup,
            targets=self._chosen_files,
        )
        self.undo_button = self.bar.undo_button
        self.on_write(
            self.undo_button,
            "undo a replacement",
            self.undo_replacements,
            targets=lambda: self._receipts,
        )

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

    def refresh(self) -> None:
        """Read the summary and the list again, off the GUI thread."""

        if self._closed:
            return
        if self._reader.busy:
            # What that read brings can be older than the check or the write that just ended.
            self._reader.replace_when_idle(self.refresh)
            return
        lease = getattr(self._window, "writer_lease_controller", None)
        holder = lease.tool_server_holder() if lease is not None else None
        run_id = self._replace_run if self._receipts else None
        recheck = getattr(self._window, "integrity_recheck", None)
        check = recheck().fitting_repairs if recheck is not None else None

        selected = self.mode.value() == "selected"
        selection = self._selection if selected else ()
        complete = bool(selection) and len(selection) == self._selection_count
        failed = dict(self._failures)
        started = self._selection_started if self._finished else None

        def findings(fetch: Callable[[dict[str, Any]], Any], count: Callable[[], Any]) -> object:
            first = True

            def read(statuses: list[str], paths: tuple[Path, ...] = ()) -> Any:
                nonlocal first
                options: dict[str, Any] = {"statuses": statuses, "limit": 1_000}
                if paths:
                    options["paths"] = paths
                if not first:
                    options["include_summary"] = False
                first = False
                return fetch(options)

            if selected:
                if not complete or started is None:
                    # Historical results are not evidence of a fresh check of these files.
                    eligible = int(count().get("selected") or 0) if complete else 0
                    page = read(list(LISTED), selection[:1]) if selection else {}
                    return {"summary": page.get("summary"), "eligible": eligible}
                return _with_repairs(_selected_findings(read, selection, failed, started), check)
            return _with_repairs(_read_findings(read), check)

        if holder is None:
            if lease is not None and (reason := lease.unrouted_tool_reason()):
                self._on_read_failed("findings", reason)
                return
            saved, create_service = self._service, self._window._create_ui_automation_service

            def read_local(_progress: Progress) -> object:
                service = saved if saved is not None else create_service()
                return _with_undone(
                    findings(
                        lambda options: service.decode_findings(**options),
                        lambda: service.audit_decodes(
                            mode="all", paths=selection, count_only=True, include_failed=True
                        ),
                    ),
                    run_id,
                    lambda run: service.lossless_repairs_journal(run_id=run, limit=MAX_REPLACED),
                )

            self._reader.start("findings", read_local)
            return

        route = ToolWriteRoute(lease, holder)

        changed_message = words.DECODE_WRITER_CHANGED()

        def read(_progress: Progress) -> object:
            server = route.connect_server()
            if server is None:
                raise RuntimeError(changed_message)

            def fetch(options: dict[str, Any]) -> Any:
                if "paths" in options:
                    options["paths"] = [str(path) for path in options["paths"]]
                return server.call(_FINDINGS, options)

            return _with_undone(
                findings(
                    fetch,
                    lambda: server.call(
                        _AUDIT,
                        {
                            "mode": "all",
                            "paths": [str(p) for p in selection],
                            "count_only": True,
                            "include_failed": True,
                        },
                    ),
                ),
                run_id,
                lambda run: server.call(_JOURNAL, {"run_id": run, "limit": MAX_REPLACED}),
            )

        self._reader.start("findings", read)

    def _on_read(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        self._listed = True
        items = [dict(item) for item in result.get("items") or []]
        if "eligible" in result:
            self._eligible = int(result["eligible"])
            if not self._valid_selection():
                self._refused(words.DECODE_NO_RESULT())
                items = [_skipped(path, words.DECODE_NO_RESULT()) for path in self._selection]
        summary = result.get("summary")
        self._show_summary(summary if isinstance(summary, Mapping) else None)
        if self._pending_result is not None:
            # The audit counts saved results. A fresh finding can already have disappeared
            # (for example after a rescan). Only claim completion once every row agrees.
            checked = self._pending_result
            self._pending_result = None
            skipped = sum(item.get("status") == "skipped" for item in items)
            complete = self._check_ended(checked)
            if checked.get("status") == "completed" and skipped > self._left:
                self._left = skipped
                self._ended = "part"
                self._say(words.TOOL_PAGE_UNREAD(n=skipped))
            else:
                self._say(result_text(checked), "ok" if complete else "neutral")
        self.show_items(items, total=int(result.get("total") or 0))
        self._drop_undone(result.get("undone") or ())

    def _drop_undone(self, undone: Collection[str]) -> None:
        """Offer no Undo for a replacement that was undone in Activity meanwhile."""

        left = tuple(item for item in self._receipts if item.repair_id not in undone)
        gone = len(self._receipts) - len(left)
        if not gone or self._runner.phase in _WRITES:
            return  # a running write says by itself what it did
        self._receipts = left
        if self.status_text == self._replaced_text:
            self._say(words.DECODE_ALREADY_BACK(n=gone), activity=True)
        self._update()

    def _on_read_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._listed = False
            self._coverage_text = words.DECODE_READ_FAILED(message=audio_problem(message)[:300])
            self.coverage.show_text(self._coverage_text)
            if self.mode.value() == "selected" and self._finished:
                self._pending_result = None
                self._ended, self._left = "part", len(self._selection)
                self._say(self._coverage_text, "danger")
                self.show_items([_skipped(path, self._coverage_text) for path in self._selection])
            if not self._rows:  # an empty list says nothing about files nobody could list
                self.list_note.hide()

    def _show_summary(self, summary: Mapping[str, Any] | None) -> None:
        self._summary = summary
        self._coverage_text = coverage_text(summary)
        self.coverage.show_text(self._coverage_text)
        self.coverage.setToolTip(summary_text(summary))  # with the verdicts of the chips
        whole = int((summary or {}).get("in_scope") or 0)
        # Only the whole Library's count is known before a check selects its files.
        # A broad warning only, at 100 times playback speed plus 20 ms per file.
        # Once running, the actual pace supplies the estimate.
        seconds = float((summary or {}).get("duration_seconds") or 0)
        long_check = seconds / 100 + whole * 0.02 >= 2 * 86400
        card = self.mode.cards["all"]
        note = words.DECODE_CHOICE_ALL_NOTE if long_check else words.DECODE_ALL_BRIEF
        card.choice = replace(card.choice, note=note())
        self.mode.set_counts({"all": whole} if whole else {})

    def show_items(self, items: list[dict[str, Any]], *, total: int | None = None) -> None:
        self._rows = _rows(items)
        self._total = max(len(items), total or 0)
        listed = Counter(row.kind for row in self._rows)
        counts = {"": self._total}
        if self._total == len(items):
            counts |= {value: listed[value] for value, _text, _tip in _VERDICT_CHIPS if value}
        elif self._summary is not None:
            # A part of the list says nothing about the rest; the damage is counted apart.
            undecodable = int(self._summary.get("undecodable") or 0)
            damaged = int(self._summary.get("damaged") or 0) - undecodable
            counts |= {"undecodable": undecodable, "damaged": max(0, damaged)}
        self.chips.set_counts(counts)
        self._fill()

    def _fill(self) -> None:
        """List the files of the chosen verdict; the files selected before stay selected."""

        chosen = self.chips.value()
        before = {item.get("path") for item in self.selected_items()}
        self._shown = [row for row in self._rows if chosen in {"", row.kind}]
        table = self.table
        table.setUpdatesEnabled(False)
        table.blockSignals(True)
        try:
            table.clearSelection()
            table.setRowCount(len(self._shown))
            for index, row in enumerate(self._shown):
                for column, text in enumerate(row.cells):
                    cell = QTableWidgetItem(text)
                    cell.setToolTip(row.tip)
                    table.setItem(index, column, cell)
            fit_table_contents(table)
            model, selection = table.model(), QItemSelection()
            for index, row in enumerate(self._shown if before else ()):
                if row.item.get("path") in before:
                    selection.select(model.index(index, 0), model.index(index, 0))
            table.selectionModel().select(
                selection,
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        finally:
            table.blockSignals(False)
            table.setUpdatesEnabled(True)
        any_listed = bool(self._rows)
        # Without a list its place stays, empty, so the parts above keep together.
        for part in (self.chips, self.table, self.why):
            part.setVisible(any_listed)
        if any_listed:
            hidden = self._total > len(self._rows)
            note = words.DECODE_LISTED(shown=len(self._rows), total=self._total) if hidden else ""
        elif self._summary is None or self.mode.value() == "selected":
            note = ""
        else:
            seen = int(self._summary.get("current_results") or 0) or int(
                self._summary.get("verified_current") or 0
            )
            note = words.DECODE_NONE_FOUND() if seen else words.DECODE_NONE_CHECKED()
        self.list_note.setText(note)
        self.list_note.setVisible(bool(note))
        self._selected()

    def selected_items(self) -> list[dict[str, Any]]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self._shown[row].item for row in rows if 0 <= row < len(self._shown)]

    def _selected(self) -> None:
        """The selected file in full, in the pane."""

        rows = self.table.selectionModel().selectedRows()
        current = self.table.currentRow()
        chosen = {index.row() for index in rows}
        row = current if current in chosen else min(chosen, default=-1)
        item = self._shown[row].item if 0 <= row < len(self._shown) else None
        self.why.show_why(
            _why(item) if item is not None else None,
            self._row_actions(item) if item is not None else (),
            writes=False,
        )
        self._update()

    def _row_actions(self, item: Mapping[str, Any]) -> tuple[InspectorAction, ...]:
        menus = getattr(self._window, "track_menu_controller", None)
        path = Path(str(item.get("path") or ""))
        actions: tuple[InspectorAction, ...] = ()
        if not item.get("path"):
            return ()
        repairs = item.get("repairs")
        if item.get("repair_length") or (repairs and "unavailable" not in repairs):
            actions = (
                InspectorAction(
                    words.REPAIR_FILES_NAME(), lambda: self.repair_requested.emit((path,))
                ),
            )
        elif _kind(item) in _DAMAGE and not repairs:
            wiring = getattr(self._window, "tools_wiring", None)
            if wiring is not None:
                actions = (
                    InspectorAction(
                        words.TOOLS_CATALOG_BACKUP_COMPARE_NAME(),
                        lambda: wiring.open_for_files("backup_compare", (path,)),
                    ),
                )
        if menus is None:
            return actions
        offered = (menus.play_item((path,)), menus.show_in_library_item((path,), source="Tools"))
        return actions + tuple(
            InspectorAction(entry.text, entry.trigger, entry.tooltip, entry.enabled)
            for entry in offered
        )

    # -- what the page says --------------------------------------------------------------------

    def _say(self, text: str, tone: Tone = "neutral", *, activity: bool = False) -> None:
        """What the page says about its last step: in the running line while a step runs or
        waits, else in the result card (``activity``: with View in Activity)."""

        self.status_text = text
        self._said = (text, tone, activity)
        self._card_shown = False
        self._show_said()

    def _refused(self, text: str) -> None:
        self._say(text, "danger")

    def _show_said(self) -> None:
        text, tone, activity = self._said
        if self._runner.busy or self._paused_run is not None:
            self.run_line.progress_label.setText(text)
            self.outcome.hide()
            self._card_shown = False
        elif not self._card_shown:  # once: a card the person closed stays closed
            self._card_shown = True
            actions = (
                [(words.HOME_VIEW_ACTIVITY(), self.activity_requested.emit)] if activity else []
            )
            self.outcome.show_outcome(text, tone, actions)

    # -- the run -----------------------------------------------------------------------------

    def _since_changed(self) -> None:
        if self.mode.value() == "not_verified_since":
            self._mode_changed()

    def _mode_changed(self) -> None:
        # Choosing other files starts over at the first step; the last run's summary is about
        # other files (0.9.8: it stayed).
        self._say("")
        self._finished = self._listed = False
        self._eligible = self._selection_started = None
        self._pending_result = None
        self._failures.clear()
        self.chips.set_value("")
        self.show_items([])
        if self.isVisible():
            self.refresh()
        self._update()

    def _chosen(self) -> tuple[str, QDate, int]:
        return self.mode.value(), self.since.date(), self.workers.value()

    def _start_again(self) -> None:
        self.start()

    def start(self) -> bool:
        """Start the check (False while one runs or after shutdown)."""

        if self._closed or not self._valid_selection():
            return False
        if self._runner.busy:
            self._refused(words.DECODE_WAIT())
            return False
        if self._paused_run is not None:
            self._refused(words.DECODE_PAUSED_FIRST())
            return False
        lease = getattr(self._window, "writer_lease_controller", None)
        route = ToolWriteRoute.at_click(
            lease, self._refused, action="check these files", retry=self._start_again
        )
        if route is None:
            return False
        token = RunToken()
        mode = self.mode.value()
        selected = mode == "selected"
        if selected:
            mode = "all"
            self._pending_result = None
            self._selection_started = datetime.now(UTC)
            self._failures.clear()
            self._finished = self._listed = False
            self.show_items([])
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
        self._stream_only = mode == "stream_only"
        if route.holder is not None:
            arguments: dict[str, Any] = {"mode": mode}
            if selected:
                arguments.update(paths=[str(path) for path in self._selection], include_failed=True)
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
        if selected:
            local.update(paths=self._selection, include_failed=True)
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
            self._show_verify_status(words.DECODE_CHOOSING())
            self._ticker.start()
        self._update()
        return started

    def _show_verify_status(self, text: str) -> None:
        self._say(f"{words.HOME_RUNNING_SERVER()} · {text}" if self._verify_on_server else text)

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
        self._update()

    def cancel(self) -> None:
        """0.8.61: Cancel asks first, then ends the check (or the write) and discards the run;
        every result so far is kept. The comparison before a replacement writes nothing, so it
        ends without a question."""

        phase = self._runner.phase
        writing = phase in _WRITES
        name = words.TOOLS_CATALOG_DECODE_VERIFY_NAME
        if writing:
            name = words.DECODE_REPLACE_JOB if phase == "replace" else words.DECODE_RUNNING_UNDO
        progress = self._progress
        if phase == "replace_preview" or confirm_cancel(
            self,
            name(),
            done=progress.done if progress.started and not writing else 0,
            total=progress.total if not writing else None,
            unit="files",
            writes_files=writing,
            paused=self._paused_run is not None,
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        paused_run = self._paused_run
        if isinstance(paused_run, _PausedLocal) and not self._runner.busy:
            self._paused_run = None
            self._say(words.DECODE_CANCELLED())
        elif isinstance(paused_run, _PausedDecode) and not self._runner.busy:
            self._paused_run = None
            server_run = paused_run
            self._runner.start(
                "stop_paused",
                lambda _progress: server_run.server.control(server_run.run_id, "cancel"),
            )
            self._show_verify_status(words.DECODE_CANCEL_PAUSED())
        elif self._token is not None and self.running:
            self._token.cancel()
            self._show_verify_status(words.DECODE_CANCELLING())
        elif self._runner.phase in _STEPS:
            self._step.cancel()
        self._update()

    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if self._closed:
            return
        if phase != "verify":
            if total:
                self.progress_bar.setRange(0, total)
                self.progress_bar.setValue(done)
                text = words.DECODE_COUNT(detail=text, done=done, total=total)
            self._say(text)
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
            if (
                phase == "verify"
                and not isinstance(result, _PausedDecode)
                and not value.get("status")
            ):
                self._on_failed(phase, words.DECODE_SEE_ACTIVITY())  # it said nothing
                return
            if self.mode.value() == "selected":
                for failure in value.get("failures") or ():
                    if isinstance(failure, Mapping) and failure.get("path"):
                        self._failures[Path(str(failure["path"]))] = words.DECODE_NO_RESULT()
            self._finished, self._ended, self._listed = True, "early", False
            local, self._local_run = self._local_run, None
            if isinstance(result, _PausedDecode):
                self._paused_run = result
                if discard:
                    self._send_cancel()
                    return
                self._say(words.DECODE_PAUSED_SERVER())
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
                self._say(result_text(done))
            elif phase == "stop_paused":
                if value.get("status") != "cancelled":
                    self._on_failed(phase, words.DECODE_SEE_ACTIVITY())
                    return
                previous = value.get("result")
                saved = previous if isinstance(previous, Mapping) else {}
                self._say(result_text({**saved, "status": "stopped"}))
            else:
                whole = _with_earlier(local[3] if local is not None else {}, value)
                if local is not None and not self._stream_only and checked_all(whole):
                    seconds = (
                        self._progress.elapsed_seconds()
                        if local[2] and self._progress.started
                        else value.get("elapsed_seconds")
                    )
                    self.last_batch = timing(whole.get("processed"), seconds, datetime.now(UTC))
                if self.mode.value() == "selected":
                    # A file gone from inventory still belongs to the requested selection.
                    short = self._selection_count - _in_run(whole)
                    excluded = _int(whole, "not_found") + _int(whole, "scan_errors")
                    other = max(
                        0,
                        _int(whole, "not_current_inventory")
                        - _int(whole, "gone")
                        - _int(whole, "not_found"),
                    )
                    if short > excluded + other:
                        whole = {
                            **whole,
                            "not_found": _int(whole, "not_found") + short - excluded - other,
                        }
                    # Green only when every file has a result (0.9.9).
                    self._pending_result = whole
                    self._say(words.DECODE_RESULT_LOADING())
                else:
                    self._say(result_text(whole), "ok" if self._check_ended(whole) else "neutral")
            self._verify_on_server = isinstance(self._paused_run, _PausedDecode)
            self.refresh()
            shell = getattr(self._window, "shell", None)
            if shell is not None and hasattr(shell, "mark_home_stale"):
                shell.mark_home_stale()
        elif isinstance(result, NoAnswer):
            lost = words.DECODE_LOST_UNDO if phase == "undo" else words.DECODE_LOST_REPLACE
            self._say(lost(), "danger", activity=True)
            self._after_write()
        elif phase == "replace_preview" and isinstance(result, ToolWritePreview):
            self._confirm_replace(result)
        elif phase == "replace":
            self._replaced(value)
        elif phase == "undo":
            self._undone(value)
        self._update()

    def _check_ended(self, result: Mapping[str, Any]) -> bool:
        """Keep how the check ended, for the step Review; True: every file has its result."""

        self._left = unchecked_files(result)
        if result.get("status") != "completed":
            self._ended = "early"
        elif checked_all(result):
            self._ended = "whole"
        else:
            self._ended = "part" if self._left else "none"
        return self._ended == "whole"

    def _on_failed(self, phase: str, message: str) -> None:
        self._ticker.stop()
        if self._closed:
            return
        self._token = None
        self._local_run = None
        on_server, self._verify_on_server = self._verify_on_server, False
        if phase in {"verify", "stop_paused"}:
            self._finished, self._ended, self._listed = True, "early", False
        prefix = {
            "verify": (words.DECODE_SERVER_FAILED() if on_server else words.DECODE_ENDED()),
            "stop_paused": words.DECODE_CANCEL_FAILED(),
            "replace_preview": words.DECODE_PREVIEW_FAILED(),
            "replace": words.DECODE_REPLACE_ENDED(),
            "undo": words.DECODE_UNDO_ENDED(),
        }.get(phase, words.DECODE_OTHER_ENDED())
        self._say(f"{prefix}: {audio_problem(message)[:300]}", "danger", activity=phase in _WRITES)
        if phase in _WRITES:
            self._after_write()  # it can have written files before it ended
        else:
            self.refresh()
        self._update()

    # -- Replace from backup -----------------------------------------------------------------

    def _replaceable(self) -> list[dict[str, Any]]:
        return [item for item in self.selected_items() if _can_replace(item)]

    def _chosen_files(self) -> tuple[str, ...]:
        return tuple(str(item.get("path")) for item in self._replaceable())

    def replace_from_backup(self) -> None:
        """Look for cleaner copies of the selected damaged files; nothing is written yet."""

        files = self._replaceable()
        controller = getattr(self._window, "writer_lease_controller", None)
        if self._closed:
            return
        if report_blocker(words.DECODE_WAIT_COMPARE() if self._runner.busy else "", self._refused):
            return
        if self._paused_run is not None:
            self._refused(words.DECODE_PAUSED_FIRST())
            return
        if not files:
            self._refused(words.DECODE_CHOOSE())
            return
        route = ToolWriteRoute.at_click(
            controller,
            self._refused,
            action="replace files",
            retry=SameClick(
                self.replace_from_backup,
                lambda: tuple(str(item["path"]) for item in self._replaceable()),
                "Replace from backup",
            ),
        )
        if route is None:
            return
        paths = [Path(str(item["path"])) for item in files][:MAX_REPLACED]
        local = self._automation()
        self._step = step = RunToken()
        self.progress_bar.setRange(0, 0)
        self._runner.start(
            "replace_preview",
            lambda progress: route.preview(
                local,
                lambda service: service.preview_backup_replacement(
                    paths, is_cancelled=step.cancelled, progress=progress
                ),
            ),
        )
        self._say(words.DECODE_COMPARING(n=len(paths)))
        self._update()

    def _confirm_replace(self, prepared: ToolWritePreview) -> None:
        if self._step.stopped or prepared.data.get("cancelled"):
            self._say(words.DECODE_REPLACE_CANCELLED())
            return
        if not self.isVisible():
            self._say(words.DECODE_RETURN())
            return
        from beatneat.ui import lossless_repair_flow

        self._say("")
        preview = prepared.data
        ready = [item for item in preview.get("items") or [] if item.get("status") == "ready"]
        if not ready or not preview.get("confirmation_id"):
            action = lossless_repair_flow.display_action("backup_replacement")
            left_out = lossless_repair_flow.left_out(preview.get("items") or [])
            self._say(_with_lines(action.nothing, left_out))
            return
        spec = lossless_repair_flow.confirmation("backup_replacement", preview, undo_here=True)
        if not self._confirm(spec):
            self._say(words.DECODE_REPLACE_CANCELLED())
            return
        if self._closed or not prepared.route.allows_apply(self._refused):
            return
        paths = [Path(str(item["path"])) for item in ready]
        confirmation = str(preview["confirmation_id"])
        self._step = step = RunToken()

        def work(progress: Progress) -> object:
            return prepared.route.answered(
                lambda: prepared.service.execute_backup_replacement(
                    paths,
                    confirmation_id=confirmation,
                    is_cancelled=step.cancelled,
                    progress=progress,
                ),
            )

        self.progress_bar.setRange(0, 0)
        self._runner.start("replace", work)
        self._say(words.DECODE_REPLACING(n=len(paths)))

    def _confirm(self, spec: WriteConfirmationSpec) -> bool:
        from beatneat.ui.write_confirmation import confirm_write

        return confirm_write(self, spec)

    def _replaced(self, result: Mapping[str, Any]) -> None:
        from beatneat.ui import lossless_repair_flow

        entries = [item for item in result.get("results") or [] if isinstance(item, Mapping)]
        receipts = tuple(
            _Receipt(str(item["repair_id"]), str(item.get("path") or ""))
            for item in entries
            if item.get("state") == "REPAIRED" and item.get("repair_id")
        )
        if receipts:
            self._receipts = receipts
            run = result.get("run_id")
            self._replace_run = run if isinstance(run, str) else None
        if lossless_repair_flow.nothing_done(result):
            self._say(words.DECODE_REPLACE_CANCELLED())
        else:
            text = lossless_repair_flow.outcome_text(
                "backup_replacement", dict(result), undo_here=bool(receipts)
            )
            repaired = int(result.get("repaired_count") or 0)
            failed = int(result.get("failed_count") or 0)
            # One that stopped half-way keeps its original in recovery; Activity says why.
            kept = int(result.get("kept_in_recovery_count") or 0)
            cancelled = bool(lossless_repair_flow.not_started(result))
            tone: Tone = "neutral" if cancelled or not repaired else "ok"
            self._say(
                _with_lines(text, _errors(entries)),
                "danger" if failed or kept else tone,
                activity=bool(repaired or failed or kept),
            )
            self._replaced_text = self.status_text
        self._after_write()

    def _after_write(self) -> None:
        """The list here, and what the window keeps of the files (Library, Review, Home and
        Activity), are read again: this page or the automation server wrote them."""

        self.refresh()
        tools = getattr(self._window, "tools_wiring", None)
        if tools is not None:
            tools.after_tool_write("decode_verify")

    # -- Undo --------------------------------------------------------------------------------

    def undo_replacements(self) -> None:
        """Put the originals of this page's last replacement back (it asks first). The same
        receipts, and the same Undo, as Activity's."""

        receipts = self._receipts
        if self._closed or not receipts:
            return
        if report_blocker(words.DECODE_WAIT_COMPARE() if self._runner.busy else "", self._refused):
            return
        if self._paused_run is not None:
            self._refused(words.DECODE_PAUSED_FIRST())
            return
        controller = getattr(self._window, "writer_lease_controller", None)
        route = ToolWriteRoute.at_click(
            controller, self._refused, action="undo this change", retry=self.undo_replacements
        )
        if route is None:
            return
        if not self._confirm(_undo_spec(receipts)):
            self._say(words.DECODE_UNDO_CANCELLED())
            return
        # The window closed, or Activity undid them, while the question was open.
        if self._closed or self._receipts is not receipts:
            self._say(words.DECODE_UNDO_CANCELLED())
            return
        if not route.allows_apply(self._refused):
            return
        local = self._automation()
        self._step = step = RunToken()

        def work(progress: Progress) -> object:
            service = route.service(local)
            return route.answered(
                lambda: service.undo_lossless_repairs(
                    repair_ids=[receipt.repair_id for receipt in receipts],
                    is_cancelled=step.cancelled,
                    progress=progress,
                ),
            )

        self.progress_bar.setRange(0, 0)
        self._runner.start("undo", work)
        self._say(words.DECODE_RUNNING_UNDO())

    def _undone(self, result: Mapping[str, Any]) -> None:
        # A result names its repair; the file is the one of its receipt.
        paths = {item.repair_id: item.path for item in self._receipts}
        entries = [
            {"path": paths.get(str(item.get("repair_id"))), **item}
            for item in result.get("results") or []
            if isinstance(item, Mapping)
        ]
        back = [item for item in entries if item.get("state") == "UNDONE"]
        undone = {str(item.get("repair_id")) for item in back}
        left = tuple(item for item in self._receipts if item.repair_id not in undone)
        self._receipts = left
        # Put back before, in Activity: not by this Undo.
        already = sum(bool(item.get("already_undone")) for item in back)
        count = len(back) - already
        text = words.DECODE_UNDONE(n=count)
        lines = errors = _errors(entries)
        cancelled = bool(left) and bool(result.get("cancelled"))
        failed = bool(errors) or (bool(left) and not cancelled)
        if cancelled and entries:
            lines = (words.DECODE_UNDO_STOPPED(), *lines)
        elif cancelled:  # before the first file
            text = words.DECODE_UNDO_CANCELLED()
        if already and count:
            lines = (words.DECODE_ALREADY_BACK(n=already), *lines)
        elif already:
            text = words.DECODE_ALREADY_BACK(n=already)
        self._say(
            _with_lines(text, lines),
            "danger" if failed else "neutral" if cancelled else "ok",
            activity=True,
        )
        self._after_write()

    # -- state -------------------------------------------------------------------------------

    def _update(self) -> None:
        if self._closed:
            return
        phase = self._runner.phase if self._runner.busy else ""
        paused_run = self._paused_run is not None
        under_way = bool(phase) or paused_run
        ready = not under_way
        self._show_steps(phase)
        self.mode.setEnabled(ready)
        mode = self.mode.value()
        since, stream = mode == "not_verified_since", mode == "stream_only"
        self._since_label.setVisible(since)
        self.since.setVisible(since)
        self.workers.setVisible(stream)
        self._mode_options.setVisible(since or stream)
        self._mode_options.setEnabled(ready)
        self.summary.setVisible(ready)
        self.run_line.setVisible(under_way)
        if under_way:
            self._show_run(phase)
        else:
            self._show_start(mode)
        # Off as well as hidden: a shortcut or a program can still press them.
        self.start_button.setEnabled(ready and self._valid_selection())
        self._show_bar(ready=ready)
        self._show_said()

    def reading_results(self) -> bool:
        return self._reader.busy

    def _show_steps(self, phase: str) -> None:
        checking = phase in {"verify", "stop_paused"} or self._paused_run is not None
        if self._summary is not None:
            self.coverage.show_text(
                words.DECODE_BEFORE(results=self._coverage_text)
                if checking
                else self._coverage_text
            )
        self.list_note.setVisible(bool(self.list_note.text()) and not checking and self._listed)
        # 0.9.8: a paused check is still on Check (it showed the results).
        if checking:
            step = PAGE_CHECK
        elif phase in _WRITES:
            step = PAGE_APPLY
        elif self._receipts and not phase:
            step = PAGE_DONE
        elif phase or self._finished:
            step = PAGE_REVIEW
        else:
            step = PAGE_SCOPE
        # 0.9.9: no green check for a check that left a file without a result.
        whole = (self._ended == "whole" or not self._finished) and not without_result(self._summary)
        partial = frozenset() if whole else frozenset({PAGE_CHECK, PAGE_REVIEW})
        if (step, partial) != (self.steps.current, self.steps.partial):
            self.steps.set_current(step, partial=partial)
        if checking:
            check = words.TOOL_PAGE_FACT_PAUSED if self.paused else words.TOOL_PAGE_FACT_CHECKING
        else:
            check = words.TOOL_PAGE_FACT_READS
        if self._rows:
            review = words.TOOL_PAGE_FACT_FOUND(n=self._total)
        else:
            review = self._empty_fact() if self._finished else ""
        chosen = _CHOICE_TITLES.get(self.mode.value())
        self.steps.set_facts(
            {
                PAGE_SCOPE: self._selection_title()
                if self.mode.value() == "selected"
                else chosen()
                if chosen is not None
                else "",
                PAGE_CHECK: check(),
                PAGE_REVIEW: review,
            }
        )

    def _empty_fact(self) -> str:
        """What the step Review says of a list without files after a check. The list is of the
        whole Library, so "Nothing found" stands only when each file of the check has a result,
        and so has every other file of the Library when the list was read since (0.9.9)."""

        if self._ended == "early":
            return words.TOOL_PAGE_FACT_UNFINISHED()
        left = self._left if self._ended == "part" else 0
        if self._listed:
            left = max(left, without_result(self._summary))
        if left and self._ended != "none":
            return words.TOOL_PAGE_UNREAD(n=left)
        if self._ended == "none":
            return words.TOOL_PAGE_FACT_READ(n=0)
        return words.TOOL_PAGE_FACT_NOTHING() if self._listed else ""

    def _show_start(self, mode: str) -> None:
        """The button that starts the check, and what it will do. Only for the whole Library is
        the number of files known before the run selects them (review T1008d of 0.8.64)."""

        whole = int((self._summary or {}).get("in_scope") or 0)
        self.start_button.setText(
            words.DECODE_CHECK_COUNT(n=self._selection_count)
            if mode == "selected"
            else words.DECODE_CHECK_COUNT(n=whole)
            if mode == "all" and whole
            else words.TOOL_PAGE_CHECK()
        )
        title = _CHOICE_TITLES.get(mode)
        self.summary.headline_label.setText(
            self._selection_title() if mode == "selected" else title() if title is not None else ""
        )
        self.summary.note_label.setText(self._reading_note(mode == "stream_only"))

    def _reading_note(self, stream_only: bool) -> str:
        lease = getattr(self._window, "writer_lease_controller", None)
        if lease is not None and lease.tool_server_holder() is not None:
            return words.DECODE_ON_SERVER()
        settings = getattr(self._window, "_user_settings", None)
        at_once = (
            self.workers.value()
            if stream_only
            else getattr(settings, "decode_verify_workers", None)
        )
        if isinstance(at_once, int):
            return words.DECODE_READS_ONLY_COUNT(n=at_once)
        return words.DECODE_READS_ONLY()

    def _show_run(self, phase: str) -> None:
        """The running line: what runs, and the buttons that can stop it."""

        paused_run = self._paused_run is not None
        stopping = self._token is not None and self._token.stopped
        pausing = phase == "verify" and self._verify_on_server and self.paused
        waiting = self.paused and not pausing
        if phase in _WRITES:
            title = words.DECODE_REPLACE_JOB if phase == "replace" else words.DECODE_RUNNING_UNDO
            note = words.DECODE_WRITE_NOTE() if phase == "replace" else ""
        elif phase == "replace_preview":
            title, note = words.DECODE_RUNNING_COMPARE, words.DECODE_COMPARE_NOTE()
        else:
            title = words.DECODE_RUNNING_STREAM if self._stream_only else words.DECODE_RUNNING
            title = words.TOOL_PAGE_FACT_PAUSED if waiting or phase == "stop_paused" else title
            note = words.DECODE_READS_ONLY()
        self.run_line.set_step(title(), note, writes=phase in _WRITES)
        self.pause_button.setVisible(phase == "verify" and not waiting)
        self.pause_button.setEnabled(phase == "verify" and not pausing and not stopping)
        text = words.DECODE_PAUSING() if pausing else words.TOOL_RUN_PAUSE()
        self.pause_button.setText(text)
        self.pause_button.setAccessibleName(text.rstrip("…"))
        self.continue_button.setVisible(waiting and phase in {"", "verify"})
        self.continue_button.setEnabled(not stopping)
        # Cancel asks first, except while files are only compared.
        comparing = phase == "replace_preview"
        self.cancel_button.setText(words.CANCEL() if comparing else words.TOOL_RUN_CANCEL())
        tip = words.DECODE_CANCEL_COMPARE_TIP if comparing else words.DECODE_CANCEL_CHECK_TIP
        self.cancel_button.setToolTip(
            words.DECODE_CANCEL_WRITE_TIP() if phase in _WRITES else tip()
        )
        self.cancel_button.setVisible(paused_run or phase == "verify" or phase in _STEPS)
        self.cancel_button.setEnabled(
            not self._step.stopped if phase in _STEPS else paused_run or not stopping
        )

    def _show_bar(self, *, ready: bool) -> None:
        """Replace from backup, for the selected damaged files, and Undo after it."""

        bar = self.bar
        bar.setVisible(bool(self._rows or self._receipts))
        chosen = len(self._replaceable())
        count = min(chosen, MAX_REPLACED)
        if chosen > MAX_REPLACED:
            bar.set_selection(words.DECODE_SELECTED_LIMIT(n=chosen, limit=MAX_REPLACED))
        elif chosen:
            bar.set_selection(words.DECODE_SELECTED(n=chosen))
        else:
            bar.set_selection(words.DECODE_SELECTED_NONE())
        if not ready:
            why = (
                words.DECODE_PAUSED_FIRST()
                if self._paused_run is not None
                else words.DECODE_WAIT_COMPARE()
            )
        else:
            why = words.DECODE_REPLACE_WHY() if chosen else words.DECODE_CHOOSE()
        bar.set_apply(
            words.DECODE_REPLACE_COUNT(n=count) if chosen else words.DECODE_REPLACE(),
            why,
            enabled=ready and bool(chosen),
        )
        if ready and chosen:
            bar.apply_button.setToolTip(words.DECODE_REPLACE_TIP())
        bar.done.setVisible(bool(self._receipts))
        if self._receipts:
            bar.undo_button.setText(words.DECODE_UNDO_COUNT(n=len(self._receipts)))
        bar.undo_button.setEnabled(ready and bool(self._receipts))

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._runner.busy:
            self.refresh()

    def shutdown(self) -> None:
        """The main window is closing: end the check or the write after its current file (a
        server run pauses, keeping its progress for Continue); a comparison ends for good. Later
        results go nowhere."""

        self._closed = True
        if self._token is not None:
            self._token.stop()
        self._paused_run = None
        self._local_run = None
        if self._runner.phase == "replace_preview":
            self._step.cancel()
        else:
            self._step.stop()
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
    "DecodeVerifyPage",
    "RunToken",
    "coverage_text",
    "result_text",
    "summary_text",
]
