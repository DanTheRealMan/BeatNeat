"""The full-decode verification results (0.8.37 part RP, migration ``0101_decode_verifications``).

One row per verified file, keyed by its normalized path (``db/repositories.normalize_path``, as the
inventory's), current while the file's size, modification time and the verification version are
the recorded ones (:meth:`StoredVerification.current_for`). Writes are short transactions (an
upsert per chunk of files). The verdict is stored with the sensitivity it was judged under;
:meth:`DecodeVerifyStore.rejudge` judges the stored measurements again after the setting changed,
without decoding anything.

Each full save advances a generation in the same transaction. A rejudge and an overlapping
decode can therefore distinguish two saves with identical times and measurements. Run credits
and stream checks added to the same decode keep its generation.

The summary and the lists join the current Library rows (``inventory_records``: available, not
hidden) on the normalized path and compare their size and modification time, so a file written
since it was verified counts as *changed since verified*, never as verified.

0.8.64: a result of any current version (``domain/decode_verify.CURRENT_VERSIONS``) is current;
:meth:`DecodeVerifyStore.glitch_recheck_keys` names the earlier-version MP3 results that logged
warnings, which the audit measures again for the stream check, and the files that play with
glitches are counted (:func:`glitch_count_in`) and selected (:func:`glitch_sql`) by their finding.

0.8.64: a file nothing was measured of has no row. An earlier release stored one for a file checked
without ffmpeg (``decoder_missing``): it is no current result, counts nowhere, and its file is never
verified until it is measured.

0.8.64 (review T1008h): **a saved verdict is always judged under the sensitivity chosen when it was
saved.** Each write of verdicts (:meth:`DecodeVerifyStore.put_many`, ``rejudge`` and
``put_stream_checks``) begins its transaction with SQLite's write lock (``BEGIN IMMEDIATE``) and
reads the chosen sensitivity inside it: the settings are in the same database, so a setting saved
meanwhile waits for the transaction, and one saved before it is read. Verdicts judged under another
sensitivity are not saved: the write raises :class:`SensitivityChanged`, nothing saved, and its
caller judges them again under the chosen one and saves again. Two checks that overlap under
different sensitivities cannot save a verdict of rules no longer chosen, whatever order they commit
in.

0.8.64 (review T1008j): **a decode result is saved against what its check saw of the file
immediately before it read it** (:meth:`DecodeVerifyStore.observe`: the Library row's size and
modification time, and a fingerprint of the saved result), never by a clock. Inside the save's
transaction the Library row must be the one seen and about the measured bytes; a saved result
unchanged since the read began is replaced; one of the same bytes saved meanwhile means the reads
overlapped, and the more cautious verdict stays (a healthy result never clears damage), joined
with a whole stream check the other read made (:func:`_settle`). The stream check alone saves
only while the Library row is still the walked bytes'.

0.8.64 (review T1008k): the observation also holds the header finding of the row seen
(``Observed.header_wrong``: a header finding of other bytes, or one found since, refuses the
save as ``rescanned``) and, for a file chosen from the Library, that it must still be there
(``library_required``, else ``left_library``). Overlapping reads are joined before they are
ranked: each is judged with the other's whole stream check and checksum study, so a read that
could not walk the stream never erases a completed study, and damage found apart from the
checksums stays. The same file twice in one save is settled against its first entry. Each saved
measurement carries the saving run's key (:data:`RUN_TAG`; :meth:`DecodeVerifyStore.saved_by`),
and ``after_save`` lets a run save its position in the same transaction.

Review T1008m: past :data:`MAX_CREDITED_RUNS` only the keys of finished operation runs give way
in a result's credit (a run that is paused or can go on keeps its key, up to
:data:`MAX_KEPT_RUNS`); ``after_save`` is given how many files the save counts (with those
credited without a save); and the stream check alone refuses a walk a newer decode without a
stream check came first to (:data:`NEWER_DECODE`).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import bindparam, column, literal_column, or_, select, table, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased, sessionmaker

from beatneat.db.data_generations import next_generation
from beatneat.db.left_out_files import left_out_scope, left_out_sql
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.audit_currency import saved_verdict_current
from beatneat.domain.decode_verify import (
    BEFORE_DECLARED_LENGTH,
    CURRENT_VERSIONS,
    DAMAGE_VERDICTS,
    EARLIER_VERSION,
    GLITCH_CODE,
    NO_RESULT,
    RECHECK_MIN_WARNINGS,
    STREAM_UNCHECKED_CODE,
    VERDICTS,
    DecodeMeasurement,
    Judgement,
    judgement_from_document,
    not_fully_checked,
    verdict,
    with_stream_findings,
)
from beatneat.domain.source_damage import DURATION_HEADER_CODE

# Review T1008j: the judge a save settles with (a name of its own).
_judge: Final = verdict
_CHUNK: Final = 500
_REJUDGE_CHUNK: Final = 5_000
# The verdicts no sensitivity changes: nothing found, nothing decoded, not checked (the findings of
# a decode are the same under every sensitivity: only whether they are damage changes).
SENSITIVITY_FREE: Final = ("verified", "undecodable", "decoder_missing")
# 0.8.64: what the stream check alone adds to a stored measurement (with_stream_check): a judgement
# made again from the measurement before it keeps its decode part, and gets the stream's findings.
_CHECKSUM_FIELDS: Final = frozenset({"crc_frames", "crc_placeholders", "crc_wrong", "crc_studied"})
MAX_DOCUMENT_BYTES: Final = 16_384
# Library rows that are no current files (as the audio-quality selection leaves them out).
_UNAVAILABLE: Final = ("unavailable", "missing", "error")
_COLUMNS: Final = (
    "normalized_path, path, size_bytes, modified_time_ns, verify_version, status, rules, "
    "header_wrong, measurement_document, findings_document, verified_at, verify_seconds"
)
_SAVE_COLUMNS: Final = _COLUMNS + ", generation"
# 0.8.64: the versions whose results are current, as SQL (fixed values), and that a row is a result.
_VERSIONS_SQL: Final = ", ".join(f"'{version}'" for version in CURRENT_VERSIONS)
_RESULT_SQL: Final = f"v.status <> '{NO_RESULT}'"
# 0.8.64: the verdicts a Plays with glitches finding can come with (it is information, so the
# verdict is worth a look, or damaged when the decode found damage besides), and the text of the
# finding in a stored findings document (json.dumps' default separators, as _findings_document).
_GLITCH_VERDICTS: Final = ("attention", "damaged")
# 0.8.64: the verdicts of a file that was not decoded to its end.
_NOT_DECODED: Final = frozenset({"undecodable", NO_RESULT})
# 0.8.64: how a summary or a run counts a file whose decode found nothing and whose stream check
# did not cover it.
DECODED_NOT_FULLY_CHECKED: Final = "decoded_not_fully_checked"
GLITCH_PATTERN: Final = f'%"code": "{GLITCH_CODE}"%'
UNCHECKED_PATTERN: Final = f'%"code": "{STREAM_UNCHECKED_CODE}"%'
# 0.8.64: a result decoded to its end whose stream was not checked whole: the note says so, or (an
# MP3 measured before the stream check) its measurement has no whole check (review T1008d).
_DECODED_SQL: Final = "v.status IN ('verified', 'attention', 'damaged')"
_UNCHECKED_SQL: Final = (
    f"(v.findings_document LIKE '{UNCHECKED_PATTERN}' OR ({_DECODED_SQL} "
    """AND v.measurement_document LIKE '%"codec": "mp3"%' """
    """AND v.measurement_document NOT LIKE '%"stream_state": "checked"%'))"""
)


def glitch_sql(alias: str = "inventory_records") -> str:
    """0.8.64: SQL that is true for a Library row (``alias``) whose current result carries the
    Plays with glitches finding (the Library's filter)."""

    verdicts = ", ".join(f"'{value}'" for value in _GLITCH_VERDICTS)
    return (
        "EXISTS (SELECT 1 FROM decode_verifications AS glitch "  # nosec B608 # fixed SQL
        f"WHERE glitch.normalized_path = {alias}.normalized_path "
        f"AND glitch.size_bytes = {alias}.size_bytes "
        f"AND glitch.modified_time_ns = {alias}.modified_time_ns "
        f"AND glitch.verify_version IN ({_VERSIONS_SQL}) "
        f"AND glitch.status IN ({verdicts}) "
        f"AND glitch.findings_document LIKE '{GLITCH_PATTERN}')"
    )


class SensitivityChanged(RuntimeError):
    """0.8.64 (review T1008h): a write of verdicts found, in its own transaction, another
    sensitivity chosen than the one they were judged under, and saved nothing (``saved``: the rows
    a judgement made again saved before, in its earlier transactions). Judge them again under
    ``active`` and save again (see the module)."""

    def __init__(self, active: str, saved: int = 0) -> None:
        super().__init__(f"The sensitivity chosen now is {active}; nothing more was saved.")
        self.active = active
        self.saved = saved


def chosen_sensitivity(session: Session) -> str:
    """The sensitivity chosen now (``decode_verify_sensitivity``), read in ``session``."""

    return str(UserSettingsRepository(session).load().decode_verify_sensitivity)


def _begin_writing(session: Session) -> str:
    """Begin ``session``'s transaction with SQLite's write lock (``BEGIN IMMEDIATE``), and return
    the sensitivity chosen in it (review T1008h): until it commits no setting can be saved, so
    what it saves is judged under the sensitivity chosen when it is saved."""

    connection = session.connection()
    if not getattr(connection.connection.dbapi_connection, "in_transaction", False):
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    return chosen_sensitivity(session)


def _rows_of(session: Session, statement: str, keys: Iterable[str]) -> Iterator[tuple[Any, ...]]:
    """The rows ``statement`` (ending in ``normalized_path IN``) gives for these normalized
    paths, read in ``session`` in chunks of :data:`_CHUNK` keys."""

    unique = sorted(set(keys))
    for start in range(0, len(unique), _CHUNK):
        chunk = unique[start : start + _CHUNK]
        parameters = {f"k{index}": key for index, key in enumerate(chunk)}
        placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
        for row in session.execute(text(f"{statement} ({placeholders})"), parameters):
            yield tuple(row)


def header_wrong_in(findings_document: str | None) -> bool:
    """The integrity audit found the file's header length wrong (``duration_header_wrong`` in
    the Library row's findings)."""

    if not findings_document or DURATION_HEADER_CODE not in findings_document:
        return False
    try:
        findings = json.loads(findings_document)
    except (TypeError, ValueError):
        return False
    return isinstance(findings, list) and any(
        isinstance(item, dict) and item.get("code") == DURATION_HEADER_CODE for item in findings
    )


# 0.8.64 (review T1008s): the inventory columns besides the findings that say whether the saved
# integrity audit is today's (``domain/audit_currency.CURRENCY_FIELDS``), in this order.
HEADER_CURRENCY: Final = (
    "audio_integrity_state",
    "audio_integrity_version",
    "header_duration_seconds",
    "duration_seconds",
    "fingerprint_duration_seconds",
    "fingerprint_failure_kind",
)
_CURRENCY_SQL: Final = ", ".join(HEADER_CURRENCY)


def current_header_wrong(findings_document: str | None, currency: Sequence[Any]) -> bool:
    """0.8.64 (review T1008s): whether today's integrity audit found the file's header length
    wrong: :func:`header_wrong_in` of the Library row's findings, only while today's audit stands
    behind them (``domain/audit_currency.saved_verdict_current``; a finding of an older audit
    version is no hint). ``currency``: the row's :data:`HEADER_CURRENCY` columns. The one rule
    for observing a row, judging a decode, comparing at a save and finding a header recheck."""

    return header_wrong_in(findings_document) and saved_verdict_current(
        {
            "audio_integrity_findings": findings_document,
            **dict(zip(HEADER_CURRENCY, currency, strict=True)),
        }
    )


# Review T1008k: a current Library row as a save compares it: size, modification time, and
# whether its header length is known wrong (the verdict depends on it).
_Library = tuple[int, int, bool]


def _library_rows(session: Session, keys: Iterable[str]) -> dict[str, _Library]:
    """Review T1008j: the size and modification time of the current Library row (available) of
    each of these normalized paths that has one, read in ``session``; review T1008k: and whether
    its header length is known wrong, from the same row (review T1008s: by today's audit only,
    :func:`current_header_wrong`)."""

    quoted = ", ".join(f"'{value}'" for value in _UNAVAILABLE)
    statement = (
        "SELECT normalized_path, size_bytes, modified_time_ns, audio_integrity_findings, "  # nosec B608 # fixed SQL, bound keys
        f"{_CURRENCY_SQL} FROM inventory_records WHERE COALESCE(status, '') NOT IN ({quoted}) "
        "AND normalized_path IN"
    )
    return {
        str(row[0]): (int(row[1] or 0), int(row[2] or 0), current_header_wrong(row[3], row[4:]))
        for row in _rows_of(session, statement, keys)
    }


def _digest(values: Sequence[Any]) -> str:
    """Review T1008j: a fingerprint of one saved result row (every column): any save changes it.
    Review T1008l: a credit alone does not (the runs that counted the file are no result)."""

    row = list(values)
    if len(row) > 8:
        row[8] = _without_credit(row[8])
    return hashlib.blake2b(repr(tuple(row)).encode("utf-8", "replace"), digest_size=16).hexdigest()


def _result_rows(
    session: Session, keys: Iterable[str]
) -> dict[str, tuple[str, StoredVerification | None]]:
    """Review T1008j: the saved result row of each of these normalized paths that has one: its
    fingerprint and the row read (None: a document that cannot be read), read in ``session``."""

    statement = f"SELECT {_SAVE_COLUMNS} FROM decode_verifications WHERE normalized_path IN"  # nosec B608 # fixed columns
    return {str(row[0]): (_digest(row), _row(row)) for row in _rows_of(session, statement, keys)}


def _credit_rows(session: Session, keys: Iterable[str], run: str) -> int:
    """Review T1008l: name ``run`` among the runs that counted the saved result of each of these
    normalized paths (whatever its bytes), in ``session``; how many rows changed. Nothing else of
    a row changes, and a row changed meanwhile is left as it is."""

    changed = 0
    statement = (
        "SELECT normalized_path, measurement_document FROM decode_verifications "
        "WHERE normalized_path IN"
    )
    rows: list[tuple[Any, Any, dict[str, Any]]] = []
    for key, raw in list(_rows_of(session, statement, keys)):
        try:
            whole = json.loads(str(raw))
        except ValueError:
            continue
        if isinstance(whole, dict):
            rows.append((key, raw, whole))
    finished = _finished_runs(session, [k for _, _, whole in rows for k in _credited_in(whole)])
    for key, raw, whole in rows:
        credited = _credited_in(whole)
        now = _with_credit(credited, run, finished)
        if now == credited:
            continue
        result = session.execute(
            text(
                "UPDATE decode_verifications SET measurement_document = :document "
                "WHERE normalized_path = :key AND measurement_document = :read"
            ),
            {"document": _serialized(whole, now), "key": key, "read": raw},
        )
        changed += int(getattr(result, "rowcount", 0) or 0)
    return changed


def verification_key(path: str | Path) -> str:
    """The key of one file (the inventory's normalized path)."""

    return normalize_path(Path(path))


@dataclass(frozen=True, slots=True)
class StoredVerification:
    """One stored result and the file identity it was measured on."""

    normalized_path: str
    path: str
    size_bytes: int
    modified_time_ns: int
    version: str
    status: str
    rules: str
    header_wrong: bool
    measurement: DecodeMeasurement
    judgement: Judgement
    verified_at: str
    verify_seconds: float | None
    # Review T1008l: the keys of the latest runs that counted these bytes (the latest last).
    credited: tuple[str, ...] = ()
    # 0.8.65: when the glitch check alone walked these bytes (``put_stream_checks`` keeps
    # ``verified_at``, the decode's time), or None.
    stream_checked_at: str | None = None

    def read_since(self, moment: str) -> bool:
        """Read at or after ``moment`` (an ISO time), by a decode or by the glitch check alone."""

        return self.verified_at >= moment or (
            self.stream_checked_at is not None and self.stream_checked_at >= moment
        )

    def current_for(self, size_bytes: int, modified_time_ns: int) -> bool:
        """Measured on these bytes (same size and modification time) by today's check."""

        return (
            self.size_bytes == int(size_bytes)
            and self.modified_time_ns == int(modified_time_ns)
            and self.version in CURRENT_VERSIONS
            and self.status != NO_RESULT
        )

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "status": self.status,
            "summary": self.judgement.summary,
            "findings": [finding.document() for finding in self.judgement.findings],
            "measurement": self.measurement.document(),
            "verified_at": self.verified_at,
            "sensitivity": self.rules,
        }


@dataclass(frozen=True, slots=True)
class Observed:
    """0.8.64 (review T1008j): what a check saw of one file immediately before it opened it: the
    size and modification time of its Library row (None: no current Library row) and the
    fingerprint of its saved result (None: none). A save compares them with the rows as they
    are then (:meth:`DecodeVerifyStore.put_many`); no clock orders two checks."""

    library: tuple[int, int] | None
    result: str | None
    # Review T1008k: whether that Library row knew the header length wrong (the verdict uses
    # this, so the verdict and the save's comparison come from one row), and whether the file
    # was chosen from the Library (then it is saved only while it is still there).
    header_wrong: bool = False
    library_required: bool = False


@dataclass(frozen=True, slots=True)
class VerificationEntry:
    """One result to store and the file identity it was measured on."""

    path: str
    size_bytes: int
    modified_time_ns: int
    measurement: DecodeMeasurement
    judgement: Judgement
    rules: str
    header_wrong: bool = False
    # 0.8.64 (review T1008j): what the check saw of the file before it read it (None: unknown,
    # so a saved result of the same bytes is treated as one read meanwhile).
    observed: Observed | None = None


# 0.8.64 (review T1008j): why a save left a result out (DecodeVerifyStore.refused): the file
# changed since the Library scanned it (scan it again), the Library scanned it again or it left
# the Library while it was read, a read of the same bytes that overlapped found more, a newer
# check of a file outside the Library saved meanwhile; and for the stream check alone, the row
# is no longer the walked bytes' decode without a stream check, or it was judged under other
# rules.
NEEDS_SCAN: Final = "needs_scan"
RESCANNED: Final = "rescanned"
LEFT_LIBRARY: Final = "left_library"
KEPT_MORE_CAUTIOUS: Final = "kept_more_cautious"
NEWER_RESULT: Final = "newer_result"
NOT_CURRENT: Final = "not_current"
OTHER_RULES: Final = "other_rules"
# Review T1008l: the glitch check alone found the decode judged with another header finding than
# the Library row's now: nothing saved, the next full check measures it again.
HEADER_CHANGED: Final = "header_changed"
# Review T1008m: the glitch check alone found a newer decode of the same bytes without a stream
# check saved meanwhile: nothing is settled, and the file is walked again.
NEWER_DECODE: Final = "newer_decode"
# Review T1008n: the glitch check alone found no result of the walked bytes (the file changed
# while it was walked, and a check of its new bytes saved first): the walk counts for nothing,
# and the file is walked again (a few runs at most).
CHANGED_DURING_CHECK: Final = "changed_during_check"
# Review T1008j: how cautious a verdict is: of two results of the same bytes whose reads
# overlapped, the more cautious stays (damage is never cleared by a healthy read).
_CAUTION: Final[Mapping[str, int]] = {
    NO_RESULT: -1,
    "verified": 0,
    "attention": 1,
    "damaged": 2,
    "undecodable": 2,
}


def _caution(judgement: Judgement) -> int:
    return _CAUTION.get(judgement.verdict, 1)


def _with_stream_of(
    target: DecodeMeasurement, source: DecodeMeasurement
) -> DecodeMeasurement | None:
    """Review T1008j: ``target`` (a whole MP3 decode without a whole stream check) with the
    whole stream check of ``source`` (a read of the same bytes), or None."""

    if (
        target.codec != "mp3"
        or source.codec != "mp3"
        or target.status != "decoded"
        or target.stream_state == "checked"
        or source.stream_state != "checked"
    ):
        return None
    document = _decode_part(target.document())
    document.update(
        {
            key: value
            for key, value in source.document().items()
            if key.startswith("stream_") or key in _CHECKSUM_FIELDS
        }
    )
    return DecodeMeasurement.from_document(document)


# Review T1008j: a saved row given the stream check of an overlapping read (its key, the row as
# read, the measurement and the judgement with that stream check).
_Joined = tuple[str, "StoredVerification", DecodeMeasurement, Judgement]


def _settle(
    entry: VerificationEntry,
    key: str,
    library: _Library | None,
    stored: tuple[str, StoredVerification | None] | None,
    active: str,
) -> VerificationEntry | tuple[str, _Joined | None]:
    """Review T1008j: what saving ``entry`` does, given the Library row (``library``: its size
    and modification time, None: no current row) and the saved result (``stored``: its
    fingerprint and row) as they are inside the save's transaction. The entry to save (with the
    stream check of an overlapping read joined when it had none), or why it is left out (and a
    row that keeps its verdict but gains the entry's stream check).

    * The Library row must be the one seen before the read (else it left the Library or was
      scanned again), and about the measured bytes (else the file changed since its scan: a
      scan is needed). A file that was outside the Library may be measured all the same.
    * A saved result unchanged since the read began is replaced. One saved meanwhile (or, for an
      entry with no observation, any saved result) about the same bytes means the reads
      overlapped: the more cautious verdict stays, so a healthy result never clears damage. One
      about other bytes is replaced when the Library has the measured bytes, else it is newer."""

    measured = (int(entry.size_bytes), int(entry.modified_time_ns))
    seen = entry.observed
    if seen is not None and seen.library is not None:
        if library is None:
            return LEFT_LIBRARY, None
        if library[:2] != seen.library or library[2] != seen.header_wrong:
            return RESCANNED, None
    elif seen is not None and seen.library_required:
        return LEFT_LIBRARY, None
    elif seen is not None and library is not None and library[2] != entry.header_wrong:
        # Review T1008l: a named file that joined the Library while it was read, judged with
        # another header finding than that row's: the row is new to this check.
        return RESCANNED, None
    if library is not None and library[:2] != measured:
        return NEEDS_SCAN, None
    digest, row = stored if stored is not None else (None, None)
    if seen is not None and digest == seen.result:
        return entry
    if row is None or row.version not in CURRENT_VERSIONS or row.status == NO_RESULT:
        return entry
    if (row.size_bytes, row.modified_time_ns) != measured:
        return (NEWER_RESULT, None) if seen is not None and library is None else entry
    # Review T1008k: the reads overlapped. Each is made conclusive first with the other's whole
    # stream check and checksum study (a read that could not walk the stream says nothing about
    # its checksums), then the more cautious verdict stays.
    ours_measured = _with_stream_of(entry.measurement, row.measurement)
    ours = (
        entry.judgement
        if ours_measured is None
        else _judge(ours_measured, active, header_wrong=entry.header_wrong)
    )
    theirs_measured = _with_stream_of(row.measurement, entry.measurement)
    if theirs_measured is not None:
        theirs = _judge(theirs_measured, active, header_wrong=row.header_wrong)
    elif row.rules == active or row.status in SENSITIVITY_FREE:
        theirs = row.judgement
    else:
        theirs = _judge(row.measurement, active, header_wrong=row.header_wrong)
    if _caution(ours) < _caution(theirs):
        if theirs_measured is None:
            return KEPT_MORE_CAUTIOUS, None
        return KEPT_MORE_CAUTIOUS, (key, row, theirs_measured, theirs)
    if ours_measured is None:
        return entry
    return replace(entry, measurement=ours_measured, judgement=ours)


# Review T1008k: the fingerprint of a result an earlier entry of the same save stands for (no
# observation equals it, so a later entry of that file is settled against it as an overlap).
_IN_THIS_SAVE: Final = "saved by an earlier entry of this save"


def _as_saved(key: str, entry: VerificationEntry, now: str) -> StoredVerification:
    """Review T1008k: ``entry`` as the row it saves (for a later entry of the same file)."""

    return StoredVerification(
        normalized_path=key,
        path=entry.path,
        size_bytes=int(entry.size_bytes),
        modified_time_ns=int(entry.modified_time_ns),
        version=entry.measurement.version,
        status=entry.judgement.verdict,
        rules=entry.rules,
        header_wrong=entry.header_wrong,
        measurement=entry.measurement,
        judgement=entry.judgement,
        verified_at=now,
        verify_seconds=None,
    )


# Review T1008k: the key in a saved measurement document of the run that saved it (so a run's
# saved files are known from the results themselves: DecodeVerifyStore.saved_by). Review T1008l:
# and the keys of the latest runs that counted these bytes (CREDIT_TAG, the latest last, at most
# MAX_CREDITED_RUNS; RUN_TAG is the latest of them). Every save of the same bytes keeps them, so a
# later save (a named Verify, another run) leaves a paused run's count as it was; a save of other
# bytes starts again. A credit is no result: it changes neither a result's fingerprint
# (:func:`_digest`) nor what a judgement made again compares.
RUN_TAG: Final = "run"
CREDIT_TAG: Final = "runs"
MAX_CREDITED_RUNS: Final = 4
# Review T1008m: past MAX_CREDITED_RUNS only the keys of finished runs give way (a run that is
# paused, or can still go on, keeps its key), up to this many keys in all.
MAX_KEPT_RUNS: Final = 16
_FINISHED_RUNS: Final = ("completed", "failed", "cancelled")
_CREDIT_KEYS: Final = frozenset({RUN_TAG, CREDIT_TAG})
# Review T1008l: the refusals that still count the file for the run (a more cautious or newer
# result of it came first): the file is credited to the run.
CREDITED_WHEN_REFUSED: Final = frozenset({KEPT_MORE_CAUTIOUS, NEWER_RESULT, NOT_CURRENT})


def _credited_in(document: Mapping[str, Any]) -> tuple[str, ...]:
    """Review T1008l: the runs a stored measurement document says counted it."""

    runs = document.get(CREDIT_TAG)
    if isinstance(runs, list):
        return tuple(run for run in runs if isinstance(run, str) and run)[-MAX_KEPT_RUNS:]
    run = document.get(RUN_TAG)
    return (run,) if isinstance(run, str) and run else ()


def _with_credit(
    credited: Sequence[str], run: str | None, finished: frozenset[str] = frozenset()
) -> tuple[str, ...]:
    """Review T1008l: ``credited`` with ``run`` (when given) as the latest. Review T1008m: past
    :data:`MAX_CREDITED_RUNS` the oldest keys of ``finished`` runs give way; a run that is
    paused or can go on keeps its key, up to :data:`MAX_KEPT_RUNS` keys in all."""

    merged = list(credited) if not run else [*(key for key in credited if key != run), run]
    excess = len(merged) - MAX_CREDITED_RUNS
    if excess > 0 and finished:
        kept: list[str] = []
        for key in merged:
            if excess > 0 and key in finished and key != run:
                excess -= 1
                continue
            kept.append(key)
        merged = kept
    return tuple(merged[-MAX_KEPT_RUNS:])


def _finished_runs(session: Session, keys: Iterable[str]) -> frozenset[str]:
    """Review T1008m: of these run keys, those of operation runs that finished (completed,
    failed or cancelled; an interrupted run can still go on), read in ``session``."""

    wanted = sorted({key for key in keys if key})
    if not wanted:
        return frozenset()
    quoted = ", ".join(f"'{status}'" for status in _FINISHED_RUNS)
    statement = f"SELECT run_id FROM operation_runs WHERE status IN ({quoted}) AND run_id IN"  # nosec B608 # fixed SQL, bound keys
    try:
        return frozenset(str(row[0]) for row in _rows_of(session, statement, wanted))
    except OperationalError:
        return frozenset()


def _credit_for(
    previous: StoredVerification | None,
    size: int,
    mtime: int,
    run: str | None,
    finished: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """Review T1008l: the runs that counted the bytes ``size`` and ``mtime`` once ``run`` saves
    them: those the saved row (``previous``) names when it is of the same bytes, and ``run``."""

    same = previous is not None and (previous.size_bytes, previous.modified_time_ns) == (
        int(size),
        int(mtime),
    )
    return _with_credit(previous.credited if same and previous is not None else (), run, finished)


def _without_credit(document: Any) -> Any:
    """Review T1008l: a stored measurement document without the runs that counted it."""

    if not isinstance(document, str) or f'"{RUN_TAG}' not in document:
        return document
    try:
        whole = json.loads(document)
    except ValueError:
        return document
    if not isinstance(whole, dict):
        return document
    return json.dumps(
        {key: value for key, value in whole.items() if key not in _CREDIT_KEYS},
        ensure_ascii=False,
        sort_keys=True,
    )


def _serialized(whole: Mapping[str, Any], credited: Sequence[str] = ()) -> str:
    """A measurement document as stored (at most :data:`MAX_DOCUMENT_BYTES`), with the runs that
    counted it (review T1008l; left out when it would not fit)."""

    document = {key: value for key, value in whole.items() if key not in _CREDIT_KEYS}
    if credited:
        document[CREDIT_TAG] = list(credited)
        document[RUN_TAG] = credited[-1]
    text_ = json.dumps(document, ensure_ascii=False, sort_keys=True)
    if len(text_) <= MAX_DOCUMENT_BYTES:
        return text_
    trimmed = dict(document)
    trimmed["error_messages"] = []
    trimmed["error"] = (trimmed.get("error") or "")[:300] or None
    text_ = json.dumps(trimmed, ensure_ascii=False, sort_keys=True)
    if len(text_) > MAX_DOCUMENT_BYTES and credited:
        trimmed = {key: value for key, value in trimmed.items() if key not in _CREDIT_KEYS}
        text_ = json.dumps(trimmed, ensure_ascii=False, sort_keys=True)
    return text_[:MAX_DOCUMENT_BYTES]


def _measurement_document(measurement: DecodeMeasurement, credited: Sequence[str] = ()) -> str:
    return _serialized(measurement.document(), credited)


def _findings_document(judgement: Judgement) -> str:
    document = json.dumps(
        [finding.document() for finding in judgement.findings], ensure_ascii=False
    )
    return document if len(document) <= MAX_DOCUMENT_BYTES else "[]"


def _row(row: Sequence[Any]) -> StoredVerification | None:
    try:
        raw = json.loads(str(row[8]))
        measurement = DecodeMeasurement.from_document(raw)
        findings = json.loads(str(row[9]))
    except (TypeError, ValueError):
        return None
    if not isinstance(findings, list):
        findings = []
    return StoredVerification(
        normalized_path=str(row[0]),
        path=str(row[1]),
        size_bytes=int(row[2]),
        modified_time_ns=int(row[3]),
        version=str(row[4]),
        status=str(row[5]),
        rules=str(row[6]),
        header_wrong=bool(row[7]),
        measurement=measurement,
        judgement=judgement_from_document(
            [item for item in findings if isinstance(item, Mapping)], str(row[5])
        ),
        verified_at=str(row[10]),
        verify_seconds=None if row[11] is None else float(row[11]),
        credited=_credited_in(raw) if isinstance(raw, Mapping) else (),
        stream_checked_at=_stream_checked_at(raw),
    )


def _stream_checked_at(raw: object) -> str | None:
    value = raw.get("stream_checked_at") if isinstance(raw, Mapping) else None
    return value if isinstance(value, str) and value else None


def _current_result_matches() -> str:
    """The SQL that keeps the results of current Library files whose bytes are the verified ones."""

    quoted = ", ".join(f"'{value}'" for value in _UNAVAILABLE)
    return (
        "i.normalized_path = v.normalized_path "
        "AND i.size_bytes = v.size_bytes "
        "AND i.modified_time_ns = v.modified_time_ns "
        f"AND COALESCE(i.status, '') NOT IN ({quoted}) "
        f"AND v.verify_version IN ({_VERSIONS_SQL}) AND {_RESULT_SQL}"
    )


def _findings_filter(keys: set[str] | None, parameters: dict[str, Any]) -> str:
    if keys is None:
        return ""
    parameters["keys"] = json.dumps(sorted(keys))
    return "AND v.normalized_path IN (SELECT value FROM json_each(:keys))"


def _current_join() -> str:
    return f"JOIN inventory_records AS i ON {_current_result_matches()}"


def current_damaged_ids_in(session: Session, inventory_ids: tuple[int, ...]) -> frozenset[int]:
    """Read damage in an exact inventory scope using the caller's transaction."""
    statement = text(
        "SELECT i.id FROM decode_verifications AS v "  # nosec B608 # fixed join and bound values
        f"{_current_join()} WHERE i.id IN :ids AND v.status IN :verdicts"
    ).bindparams(bindparam("ids", expanding=True), bindparam("verdicts", expanding=True))
    return frozenset(
        int(value)
        for value in session.scalars(
            statement, {"ids": inventory_ids, "verdicts": sorted(DAMAGE_VERDICTS)}
        )
    )


def summary_in(session: Session) -> dict[str, Any]:
    """How the current Library stands: files in scope, current verdicts, files changed since
    they were verified, never verified, and the oldest and newest verification. One scan of the
    Library's rows with one primary-key lookup each (measured at 310,000 rows: about 1 s, four
    separate joins took 6.3 s).

    0.8.64: ``current_results`` are the files with a result about their current bytes (the verdicts
    of ``by_status``). ``verified_current`` are those decoded to their end and checked whole, the
    number the results window and Home show; the others are ``not_fully_checked`` and
    ``undecodable``. A file nothing was measured of is never verified. (Before, ``verified_current``
    was every current result.)"""

    quoted = ", ".join(f"'{value}'" for value in _UNAVAILABLE)
    inside = f"(COALESCE(i.status, '') NOT IN ({quoted}))"
    current = (
        "v.normalized_path IS NOT NULL AND v.size_bytes = i.size_bytes "
        "AND v.modified_time_ns = i.modified_time_ns "
        f"AND v.verify_version IN ({_VERSIONS_SQL}) AND {_RESULT_SQL}"
    )
    glitch_verdicts = ", ".join(f"'{value}'" for value in _GLITCH_VERDICTS)
    counted = (
        f"SUM({inside})",
        f"SUM(CASE WHEN {_RESULT_SQL} THEN 1 ELSE 0 END)",
        *(
            f"SUM(CASE WHEN {current} AND v.status = '{status}' THEN 1 ELSE 0 END)"
            for status in VERDICTS
        ),
        f"MIN(CASE WHEN {current} THEN v.verified_at END)",
        f"MAX(CASE WHEN {current} THEN v.verified_at END)",
        f"SUM(CASE WHEN {current} AND v.status IN ({glitch_verdicts}) "
        f"AND v.findings_document LIKE '{GLITCH_PATTERN}' THEN 1 ELSE 0 END)",
        f"SUM(CASE WHEN {current} AND {_UNCHECKED_SQL} THEN 1 ELSE 0 END)",
        f"SUM(CASE WHEN {current} AND v.status = 'verified' "
        f"AND {_UNCHECKED_SQL} THEN 1 ELSE 0 END)",
        f"SUM(CASE WHEN {current} "
        'AND v.measurement_document LIKE \'%"codec": "mp3"%\' THEN 1 ELSE 0 END)',
        f"SUM(CASE WHEN {current} "
        'AND v.measurement_document LIKE \'%"stream_state": "checked"%\' THEN 1 ELSE 0 END)',
        f"TOTAL(CASE WHEN {inside} AND i.duration_seconds > 0 THEN i.duration_seconds END)",
    )
    inventory = aliased(InventoryRecordModel, name="i")
    results = table("decode_verifications", column("normalized_path")).alias("v")
    # 0.9.9: the files outside the scope that no check opens (``db/left_out_files``), in the same
    # read of the rows.
    left_out = left_out_sql(session, inventory, in_scope=True)
    scope = left_out_scope(session, inventory)
    row: Any = session.execute(
        select(*map(literal_column, counted), *left_out.counts())
        .select_from(inventory)
        .outerjoin(results, literal_column(f"{inside} AND v.normalized_path = i.normalized_path"))
        # 0.9.10: both are your library's alone (``db/inventory_scope``).
        .where(or_(literal_column(inside), left_out.every), *scope)
    ).one()
    in_scope = int(row[0] or 0)
    stored = int(row[1] or 0)
    by_status: dict[str, int] = {
        str(status): int(row[2 + index] or 0)
        for index, status in enumerate(VERDICTS)
        if int(row[2 + index] or 0)
    }
    oldest, newest = row[2 + len(VERDICTS)], row[3 + len(VERDICTS)]
    current_results = sum(by_status.values())
    unchecked = int(row[5 + len(VERDICTS)] or 0)
    undecodable = by_status.get("undecodable", 0)
    # 0.8.64: a file the stream check did not cover is no verified one: its decode found nothing,
    # and its glitch check is not done. An MP3 measured before the stream check is one of them: its
    # decode result stays current, its glitch check was never done.
    in_part = int(row[6 + len(VERDICTS)] or 0)
    if in_part:
        by_status[DECODED_NOT_FULLY_CHECKED] = in_part
        by_status["verified"] -= in_part
        if not by_status["verified"]:
            del by_status["verified"]
    return {
        "in_scope": in_scope,
        "duration_seconds": float(row[-4] or 0),
        "verified_current": current_results - unchecked - undecodable,
        "current_results": current_results,
        "by_status": dict(sorted(by_status.items())),
        "damaged": sum(by_status.get(status, 0) for status in DAMAGE_VERDICTS),
        # 0.8.64: of the damaged, the files that can't be decoded.
        "undecodable": undecodable,
        # 0.8.64: the current files that play with glitches (information, whatever the verdict).
        "glitches": int(row[4 + len(VERDICTS)] or 0),
        # And those the stream check covered in part or not at all (a note, whatever the verdict),
        # MP3 results from before the stream check included.
        "not_fully_checked": unchecked,
        # The MP3 files with a current result, and those whose stream was checked whole (a result
        # of the earlier version never was).
        "glitch_check": {
            "mp3": int(row[7 + len(VERDICTS)] or 0),
            "checked": int(row[8 + len(VERDICTS)] or 0),
        },
        "changed_since_verified": max(0, stored - current_results),
        "never_verified": max(0, in_scope - stored),
        # 0.9.9: no check opens these: the last scan could not read them or could not reach them,
        # or they are gone.
        "scan_errors": int(row[-1] or 0),
        "not_found": int(row[-2] or 0),
        "gone": int(row[-3] or 0),
        "oldest_verified_at": oldest,
        "newest_verified_at": newest,
    }


def never_checked(summary: Mapping[str, Any] | None) -> int:
    """How many files of the Library no decode check ever read, from :func:`summary_in`."""

    return int((summary or {}).get("never_verified") or 0)


def without_result(summary: Mapping[str, Any] | None) -> int:
    """How many files of the Library have no whole result about their current bytes, from
    :func:`summary_in`: an earlier check read some in part, a file changed since, or the scan left
    it out (0.9.9)."""

    counts = summary or {}
    return sum(
        int(counts.get(key) or 0)
        for key in (
            "never_verified",
            "changed_since_verified",
            "not_fully_checked",
            "scan_errors",
            "not_found",
        )
    )


# 0.8.64 (review T1008g): every column a judgement made again reads, and saves against.
_READ_COLUMNS: Final = (
    "normalized_path, measurement_document, header_wrong, rules, status, findings_document, "
    "verify_version, size_bytes, modified_time_ns, generation"
)


@dataclass(frozen=True, slots=True)
class _ReadRow:
    """A stored row as a judgement made again read it (:data:`_READ_COLUMNS`)."""

    normalized_path: str
    measurement: str
    header_wrong: Any
    rules: str
    status: str
    findings: str
    verify_version: str
    size_bytes: int
    modified_time_ns: int
    generation: int


def _update_if_unchanged(
    session: Session, read: _ReadRow, judged: Judgement, sensitivity: str
) -> bool:
    """Save ``judged`` under ``sensitivity`` while the row is exactly ``read``."""

    result = session.execute(
        text(
            "UPDATE decode_verifications SET status = :status, rules = :rules, "
            "findings_document = :findings WHERE normalized_path = :key "
            "AND measurement_document = :read_measurement AND header_wrong = :read_header "
            "AND rules = :read_rules AND status = :read_status "
            "AND findings_document = :read_findings AND verify_version = :read_version "
            "AND size_bytes = :read_size AND modified_time_ns = :read_mtime "
            "AND generation = :read_generation"
        ),
        {
            "key": read.normalized_path,
            "status": judged.verdict,
            "rules": sensitivity,
            "findings": _findings_document(judged),
            "read_measurement": read.measurement,
            "read_header": read.header_wrong,
            "read_rules": read.rules,
            "read_status": read.status,
            "read_findings": read.findings,
            "read_version": read.verify_version,
            "read_size": read.size_bytes,
            "read_mtime": read.modified_time_ns,
            "read_generation": read.generation,
        },
    )
    return bool(int(getattr(result, "rowcount", 0) or 0))


def _decode_part(document: Mapping[str, Any]) -> dict[str, Any]:
    """A measurement document without what the stream check alone adds to it (nor the run that
    saved it: review T1008k)."""

    return {
        key: value
        for key, value in document.items()
        if not key.startswith("stream_") and key not in _CHECKSUM_FIELDS and key not in _CREDIT_KEYS
    }


def judged_summary(
    summary: Mapping[str, Any], judged: Mapping[str, tuple[StoredVerification, Judgement]]
) -> dict[str, Any]:
    """0.8.64 (review T1008f): :func:`summary_in` with the files of
    :meth:`DecodeVerifyStore.judged_now` counted under their new verdict (in memory). Only the
    verdict buckets change: verified, not fully checked and the others count the same files
    whatever the sensitivity."""

    by_status = {str(key): int(value) for key, value in dict(summary["by_status"]).items()}
    for row, new in judged.values():
        by_status[row.status] = by_status.get(row.status, 0) - 1
        bucket: str = new.verdict
        unchecked = not_fully_checked(new) or (
            row.measurement.codec == "mp3" and row.measurement.stream_state != "checked"
        )
        if bucket == "verified" and unchecked:
            bucket = DECODED_NOT_FULLY_CHECKED
        by_status[bucket] = by_status.get(bucket, 0) + 1
    counts = {key: value for key, value in sorted(by_status.items()) if value > 0}
    return {
        **summary,
        "by_status": counts,
        "damaged": sum(counts.get(status, 0) for status in DAMAGE_VERDICTS),
    }


def damage_counts_in(session: Session) -> dict[str, int]:
    """The current Library files the decode found damaged or could not decode, by verdict:
    through the verdict index, so Home's line costs milliseconds whatever the library's size."""

    quoted = ", ".join(f"'{value}'" for value in sorted(DAMAGE_VERDICTS))
    return {
        str(status): int(count)
        for status, count in session.execute(
            text(
                f"SELECT v.status, COUNT(*) FROM decode_verifications AS v "  # nosec B608 # fixed SQL
                f"{_current_join()} WHERE v.status IN ({quoted}) GROUP BY v.status"
            )
        )
    }


def glitch_count_in(session: Session) -> int:
    """0.8.64: the current Library files that play with glitches: through the verdict index and
    a text match of the few rows worth a look or damaged, so Home's line costs milliseconds."""

    verdicts = ", ".join(f"'{value}'" for value in _GLITCH_VERDICTS)
    return int(
        session.execute(
            text(
                f"SELECT COUNT(*) FROM decode_verifications AS v {_current_join()} "  # nosec B608 # fixed SQL
                f"WHERE v.status IN ({verdicts}) AND v.findings_document LIKE :pattern"
            ),
            {"pattern": GLITCH_PATTERN},
        ).scalar_one()
        or 0
    )


def glitch_phrase(row: StoredVerification) -> str | None:
    """0.8.64: Review's sentence for a file that plays with glitches ("The audio plays with
    glitches (the music jumps at 34 places where MPEG frames are missing or damaged: 0:00, 0:03,
    0:08 and 31 more)."), or None."""

    for finding in row.judgement.findings:
        if finding.code == GLITCH_CODE:
            return f"The audio {finding.text}."
    return None


def _verdicts_up_to(session: Session, verdicts: str, limit: int) -> int:
    """How many stored results have one of ``verdicts``, counted no further than ``limit`` (the
    verdict index alone)."""

    return int(
        session.scalar(
            text(
                "SELECT count(*) FROM (SELECT 1 FROM decode_verifications "  # nosec B608 # fixed SQL
                "INDEXED BY ix_decode_verifications_status "
                f"WHERE status IN ({verdicts}) LIMIT :limit)"
            ),
            {"limit": limit},
        )
        or 0
    )


def glitch_phrases_in(
    session: Session, *, inventory_ids: Sequence[int] | None = None
) -> dict[str, str]:
    """0.8.64: Review's glitch sentence of each current Library file that plays with glitches,
    by normalized path, read in the caller's session (the rows worth a look or damaged, through
    the verdict index). An older database without the table has none.

    For the files of ``inventory_ids`` alone, the fewer are read: the library's files with such a
    verdict, or the asked ones (0.8.65: a Review page sought each of its songs among the results
    of every checked file, 3-8 ms from the disk, also when no file has a finding)."""

    verdicts = ", ".join(f"'{value}'" for value in _GLITCH_VERDICTS)
    columns = ", ".join("v." + name.strip() for name in _COLUMNS.split(","))
    parameters: dict[str, object] = {"pattern": GLITCH_PATTERN}
    try:
        if inventory_ids is None:
            source = f"decode_verifications AS v {_current_join()}"
        else:
            asked = list(dict.fromkeys(inventory_ids))
            found = _verdicts_up_to(session, verdicts, len(asked) + 1) if asked else 0
            if not found:
                return {}
            parameters["ids"] = json.dumps(asked)
            if found <= len(asked):
                source = (
                    "decode_verifications AS v "  # nosec B608 # fixed SQL and bound values
                    "INDEXED BY ix_decode_verifications_status "
                    f"CROSS JOIN inventory_records AS i ON {_current_result_matches()} "
                    "AND i.id IN (SELECT value FROM json_each(:ids))"
                )
            else:
                source = (
                    "json_each(:ids) AS wanted "
                    "CROSS JOIN inventory_records AS i NOT INDEXED ON i.id = wanted.value "
                    "CROSS JOIN decode_verifications AS v "
                    "INDEXED BY sqlite_autoindex_decode_verifications_1 "
                    f"ON {_current_result_matches()}"
                )
        rows = session.execute(
            text(
                f"SELECT {columns} FROM {source} "  # nosec B608 # fixed SQL and bound values
                f"WHERE v.status IN ({verdicts}) AND v.findings_document LIKE :pattern"
            ),
            parameters,
        ).all()
    except OperationalError:
        return {}
    phrases: dict[str, str] = {}
    for raw in rows:
        stored = _row(tuple(raw))
        if stored is not None and (phrase := glitch_phrase(stored)) is not None:
            phrases[stored.normalized_path] = phrase
    return phrases


def counts_in(session: Session) -> dict[str, int]:
    """The stored results by verdict (today's version), without reading the Library's rows:
    Analytics' figure (its one read of the Library's tracks stays one statement). The audit
    removes the results of files that left the Library (:meth:`DecodeVerifyStore.prune`).
    0.8.64: a file not checked whole is none of the verified ones."""

    return {
        str(status): int(count)
        for status, count in session.execute(
            text(
                f"SELECT CASE WHEN v.status = 'verified' AND {_UNCHECKED_SQL} "  # nosec B608 # fixed SQL
                f"THEN '{DECODED_NOT_FULLY_CHECKED}' ELSE v.status END AS kind, COUNT(*) "
                "FROM decode_verifications AS v "
                f"WHERE v.verify_version IN ({_VERSIONS_SQL}) AND {_RESULT_SQL} GROUP BY kind"
            )
        )
    }


class DecodeVerifyStore:
    """Read and write the stored verifications."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        # Review T1008i: the entries the last save of this store saved (save_results reads it).
        self._saved: list[VerificationEntry] = []
        # Review T1008j: the files the last save left out, with why (NEEDS_SCAN, RESCANNED,
        # LEFT_LIBRARY, KEPT_MORE_CAUTIOUS, NEWER_RESULT, NOT_CURRENT, OTHER_RULES), by
        # normalized path.
        self.refused: dict[str, str] = {}
        # Review T1008k: the key of the run whose results this store saves (written into each
        # result's measurement document: saved_by), and what each save also writes in its own
        # transaction (the run's position: the saved entries, given the save's session).
        self.tag: str | None = None
        # Review T1008m: it is given how many files the save counts (saved, and those counted
        # without a save of their own: credited, or settled before the store).
        self.after_save: Callable[[Session, int], None] | None = None

    def observe(
        self, keys: Iterable[str], *, library_required: bool = False
    ) -> dict[str, Observed]:
        """0.8.64 (review T1008j): what a check sees of these files (normalized paths) just
        before it reads them (:class:`Observed`), read in one snapshot. Review T1008k: with the
        header finding of the same Library row, and ``library_required`` for files chosen from
        the Library (saved only while they are still in it)."""

        wanted = list(dict.fromkeys(keys))
        if not wanted:
            return {}
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN")
            library = _library_rows(session, wanted)
            results = _result_rows(session, wanted)
        observed: dict[str, Observed] = {}
        for key in wanted:
            row = library.get(key)
            observed[key] = Observed(
                None if row is None else row[:2],
                results[key][0] if key in results else None,
                header_wrong=row is not None and row[2],
                library_required=library_required,
            )
        return observed

    def saved_by(self, run: str, *, current: bool = True) -> frozenset[str]:
        """0.8.64 (review T1008k): the normalized paths whose saved result the run ``run`` saved
        (its key in the measurement document, written with the result). Review T1008l: or
        counted: the latest runs that counted the same bytes (:data:`CREDIT_TAG`), kept by every
        later save of those bytes. Review T1008o: only while the Library has those bytes (its
        row's size and modification time are the result's): a file whose bytes changed since
        the run counted it is no longer counted for it, so Continue checks its new bytes.
        Review T1008p: ``current`` False: also those it counted for bytes the Library no longer
        has (so a run counts a file checked again once in its totals)."""

        library = (
            "AND EXISTS (SELECT 1 FROM inventory_records AS i "
            "WHERE i.normalized_path = v.normalized_path "
            "AND i.size_bytes = v.size_bytes "
            "AND i.modified_time_ns = v.modified_time_ns)"
            if current
            else ""
        )
        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        "SELECT v.normalized_path FROM decode_verifications AS v "  # nosec B608 # fixed SQL
                        "WHERE v.measurement_document LIKE :pattern "
                        "AND json_valid(v.measurement_document) "
                        "AND (json_extract(v.measurement_document, :latest) = :run OR EXISTS "
                        "(SELECT 1 FROM json_each(v.measurement_document, :credited) AS c "
                        f"WHERE c.value = :run)) {library}"
                    ),
                    {
                        "pattern": f"%{json.dumps(run)}%",
                        "latest": f"$.{RUN_TAG}",
                        "credited": f"$.{CREDIT_TAG}",
                        "run": run,
                    },
                )
            )

    def run_totals(
        self,
        run: str,
        *,
        walks: bool = False,
        leave_out: Iterable[str] = (),
        unchecked: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Review T1008q: a run's totals per file over all its parts: each file whose saved result
        names the run (it saved or counted those bytes), by that result, so a file checked again
        with new bytes counts once, by its latest result. ``files``, ``by_status`` (a verified file
        not checked whole as :data:`DECODED_NOT_FULLY_CHECKED`, as a run counts it; ``walks``: the
        stream walk's state instead, for the glitch check alone), ``not_fully_checked`` and
        ``glitches``. One grouped read of the rows that name the run.

        Review T1008r: ``changed``, the files it names whose saved result is no longer of the
        file's bytes, left out of the rest: those in ``leave_out`` (normalized paths whose file
        on disk the run found changed since) and, with ``walks``, those whose Library row has
        other bytes now (a walk of earlier bytes is never counted as current). Review T1008t:
        and ``unchecked`` (given only when some are), the files of ``unchecked`` it names that
        are not changed: this part could neither check them on disk nor read them again, so
        they are still to do and not counted as checked."""

        totals: Counter[str] = Counter()
        unchecked_files = unchecked_count = glitches = files = changed = 0
        current = (
            "EXISTS (SELECT 1 FROM inventory_records AS i "
            "WHERE i.normalized_path = v.normalized_path AND i.size_bytes = v.size_bytes "
            "AND i.modified_time_ns = v.modified_time_ns)"
            if walks
            else "1"
        )
        with self._session_factory() as session:
            for status, in_part, glitch, state, is_current, left, to_do, count in session.execute(
                text(
                    "SELECT v.status, v.findings_document LIKE :unchecked, "  # nosec B608 # fixed SQL
                    "v.findings_document LIKE :glitch, "
                    f"json_extract(v.measurement_document, '$.stream_state'), {current}, "
                    "v.normalized_path IN (SELECT value FROM json_each(:left)), "
                    "v.normalized_path IN (SELECT value FROM json_each(:unchecked_keys)), "
                    "COUNT(*) "
                    "FROM decode_verifications AS v "
                    "WHERE v.measurement_document LIKE :pattern "
                    "AND json_valid(v.measurement_document) "
                    "AND (json_extract(v.measurement_document, :latest) = :run OR EXISTS "
                    "(SELECT 1 FROM json_each(v.measurement_document, :credited) AS c "
                    "WHERE c.value = :run)) GROUP BY 1, 2, 3, 4, 5, 6, 7"
                ),
                {
                    "unchecked": UNCHECKED_PATTERN,
                    "glitch": GLITCH_PATTERN,
                    "left": json.dumps(sorted(set(leave_out))),
                    "unchecked_keys": json.dumps(sorted(set(unchecked))),
                    "pattern": f"%{json.dumps(run)}%",
                    "latest": f"$.{RUN_TAG}",
                    "credited": f"$.{CREDIT_TAG}",
                    "run": run,
                },
            ):
                count = int(count or 0)
                if left or not is_current:
                    changed += count
                    continue
                if to_do:
                    unchecked_count += count
                    continue
                files += count
                unchecked_files += count if in_part else 0
                glitches += count if glitch else 0
                if walks:
                    if state:
                        totals[str(state)] += count
                else:
                    bucket = str(status)
                    totals[
                        DECODED_NOT_FULLY_CHECKED if in_part and bucket == "verified" else bucket
                    ] += count
        return {
            "files": files,
            "changed": changed,
            **({"unchecked": unchecked_count} if unchecked_count else {}),
            "by_status": dict(sorted(totals.items())),
            "not_fully_checked": unchecked_files,
            "glitches": glitches,
        }

    def rescanned(self, run: str) -> list[str]:
        """Review T1008s: the Library paths of the files whose saved result names ``run`` (it
        saved or counted those bytes) while their available Library row has other bytes now (the
        Library scanned them again since): their result is of earlier bytes, by path."""

        quoted = ", ".join(f"'{value}'" for value in _UNAVAILABLE)
        with self._session_factory() as session:
            return [
                str(path)
                for (path,) in session.execute(
                    text(
                        "SELECT i.path FROM decode_verifications AS v "  # nosec B608 # fixed SQL
                        "JOIN inventory_records AS i ON i.normalized_path = v.normalized_path "
                        "AND (i.size_bytes <> v.size_bytes "
                        "OR i.modified_time_ns <> v.modified_time_ns) "
                        f"AND COALESCE(i.status, '') NOT IN ({quoted}) "
                        "WHERE v.measurement_document LIKE :pattern "
                        "AND json_valid(v.measurement_document) "
                        "AND (json_extract(v.measurement_document, :latest) = :run OR EXISTS "
                        "(SELECT 1 FROM json_each(v.measurement_document, :credited) AS c "
                        "WHERE c.value = :run)) ORDER BY v.normalized_path"
                    ),
                    {
                        "pattern": f"%{json.dumps(run)}%",
                        "latest": f"$.{RUN_TAG}",
                        "credited": f"$.{CREDIT_TAG}",
                        "run": run,
                    },
                )
            ]

    def counted_files(self, run: str) -> list[tuple[str, str, int, int]]:
        """Review T1008r: the files :meth:`saved_by` gives for ``run`` (its saved or counted
        results of the bytes the Library has): (normalized path, Library path, the size and
        modification time of those bytes), by normalized path, for the check on disk."""

        with self._session_factory() as session:
            return [
                (str(key), str(path), int(size), int(mtime))
                for key, path, size, mtime in session.execute(
                    text(
                        "SELECT v.normalized_path, i.path, v.size_bytes, v.modified_time_ns "
                        "FROM decode_verifications AS v JOIN inventory_records AS i "
                        "ON i.normalized_path = v.normalized_path "
                        "AND i.size_bytes = v.size_bytes "
                        "AND i.modified_time_ns = v.modified_time_ns "
                        "WHERE v.measurement_document LIKE :pattern "
                        "AND json_valid(v.measurement_document) "
                        "AND (json_extract(v.measurement_document, :latest) = :run OR EXISTS "
                        "(SELECT 1 FROM json_each(v.measurement_document, :credited) AS c "
                        "WHERE c.value = :run)) ORDER BY v.normalized_path"
                    ),
                    {
                        "pattern": f"%{json.dumps(run)}%",
                        "latest": f"$.{RUN_TAG}",
                        "credited": f"$.{CREDIT_TAG}",
                        "run": run,
                    },
                )
            ]

    def credit(self, keys: Iterable[str]) -> int:
        """Review T1008l: count these files (normalized paths) for the run :attr:`tag` without a
        save of their own: their saved result names the run among those that counted its bytes.
        How many rows changed."""

        if not self.tag:
            return 0
        with self._session_factory.begin() as session:
            return _credit_rows(session, keys, self.tag)

    def get_many(self, keys: Iterable[str]) -> dict[str, StoredVerification]:
        """The stored rows of these normalized paths (whatever their identity)."""

        wanted = sorted(set(keys))
        found: dict[str, StoredVerification] = {}
        if not wanted:
            return found
        with self._session_factory() as session:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                parameters = {f"k{index}": key for index, key in enumerate(chunk)}
                placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
                rows = session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM decode_verifications "  # nosec B608 # fixed columns, bound keys
                        f"WHERE normalized_path IN ({placeholders})"
                    ),
                    parameters,
                )
                for row in rows:
                    stored = _row(tuple(row))
                    if stored is not None:
                        found[stored.normalized_path] = stored
        return found

    def save_results(self, entries: Sequence[VerificationEntry]) -> list[VerificationEntry]:
        """:meth:`put_many`, and the entries it saved."""

        self._saved = []
        self.put_many(entries)
        return list(self._saved)

    def put_many(self, entries: Sequence[VerificationEntry]) -> int:
        """Store (replace) these results in one short transaction; how many were saved (which:
        :meth:`save_results`).

        0.8.64 (review T1008h): only while every entry was judged under the sensitivity chosen in
        that transaction; else :class:`SensitivityChanged`, nothing saved (see the module).

        Review T1008j: each against what its check saw of the file just before it read it
        (``observed``), in the same transaction, with no clock (:func:`_settle`): the Library row
        must be the one seen and about the measured bytes; a saved result unchanged since the
        read began is replaced; one of the same bytes saved meanwhile keeps the more cautious
        verdict (a healthy result never clears damage), joined with a whole stream check the
        other read made. The files left out, with why: :attr:`refused`."""

        self._saved = []
        self.refused = {}
        if not entries:
            return 0
        if any(entry.measurement.failed is not None for entry in entries):
            raise ValueError("A decode that was not completed is no result to store.")
        now = datetime.now(UTC).isoformat()
        accepted: dict[str, VerificationEntry] = {}
        refused: dict[str, str] = {}
        with self._session_factory.begin() as session:
            active = _begin_writing(session)
            if any(entry.rules != active for entry in entries):
                raise SensitivityChanged(active)
            keys = [verification_key(entry.path) for entry in entries]
            library = _library_rows(session, keys)
            current = dict(_result_rows(session, keys))
            # Review T1008l: the rows as saved before this save (the runs that counted them).
            before = {key: row for key, (_digest_, row) in current.items()}
            joined: dict[str, _Joined] = {}
            for entry, key in zip(entries, keys, strict=True):
                # Review T1008k: an entry of a file named twice is settled against the earlier.
                outcome = _settle(entry, key, library.get(key), current.get(key), active)
                if isinstance(outcome, VerificationEntry):
                    accepted[key] = outcome
                    joined.pop(key, None)
                    current[key] = (_IN_THIS_SAVE, _as_saved(key, outcome, now))
                    continue
                refused[key], kept = outcome
                if kept is None:
                    continue
                _key, kept_row, measurement, judged = kept
                if key in accepted:
                    accepted[key] = replace(
                        accepted[key], measurement=measurement, judgement=judged
                    )
                    current[key] = (_IN_THIS_SAVE, _as_saved(key, accepted[key], now))
                else:
                    joined[key] = kept
                    # Review T1008l: a later entry of the file is settled against the row as
                    # joined (so the whole walk an earlier entry gave it stays).
                    current[key] = (
                        _IN_THIS_SAVE,
                        replace(
                            kept_row,
                            measurement=measurement,
                            judgement=judged,
                            status=judged.verdict,
                            rules=active,
                        ),
                    )
            saved = list(accepted.values())
            # Review T1008m: the keys of finished runs give way first (one read for the save).
            finished = _finished_runs(
                session, [key for row in before.values() if row for key in row.credited]
            )
            if saved:
                credits = {
                    key: _credit_for(
                        before.get(key),
                        entry.size_bytes,
                        entry.modified_time_ns,
                        self.tag,
                        finished,
                    )
                    for key, entry in accepted.items()
                }
                self._upsert(session, saved, now, credits)
            for kept in joined.values():
                row = kept[1]
                self._join_stream(
                    session,
                    kept,
                    active,
                    _credit_for(row, row.size_bytes, row.modified_time_ns, self.tag, finished),
                )
            # Review T1008l: a file the run counts although nothing of its own was saved (a more
            # cautious or newer result came first) is credited to the run. Review T1008m: and
            # counted in the position saved in this same transaction.
            counted = [
                key
                for key, why in refused.items()
                if why in CREDITED_WHEN_REFUSED and key not in accepted and key not in joined
            ]
            if self.tag:
                _credit_rows(session, counted, self.tag)
            if self.after_save is not None:
                self.after_save(session, len(saved) + len(counted) + len(joined))
        self._saved = saved
        self.refused = refused
        return len(saved)

    @staticmethod
    def _join_stream(
        session: Session, joined: _Joined, active: str, credited: Sequence[str]
    ) -> None:
        """Review T1008j: give a saved result that keeps its verdict the whole stream check of an
        overlapping read of the same bytes (its version and verification time are kept)."""

        key, row, measurement, judged = joined
        session.execute(
            text(
                "UPDATE decode_verifications SET status = :status, rules = :rules, "
                "measurement_document = :measurement, findings_document = :findings "
                "WHERE normalized_path = :key AND size_bytes = :size "
                "AND modified_time_ns = :mtime AND verified_at IS :verified_at"
            ),
            {
                "key": key,
                "status": judged.verdict,
                "rules": active,
                "measurement": _measurement_document(measurement, credited),
                "findings": _findings_document(judged),
                "size": row.size_bytes,
                "mtime": row.modified_time_ns,
                "verified_at": row.verified_at,
            },
        )

    @staticmethod
    def _upsert(
        session: Session,
        entries: Sequence[VerificationEntry],
        now: str,
        credits: Mapping[str, Sequence[str]],
    ) -> None:
        # One full save per path in this batch. The counter survives pruning and reinsertion.
        generation = next_generation(session, "decode_full_saves")
        rows: list[Mapping[str, Any]] = [
            {
                "normalized_path": verification_key(entry.path),
                "path": str(entry.path),
                "size_bytes": int(entry.size_bytes),
                "modified_time_ns": int(entry.modified_time_ns),
                "verify_version": entry.measurement.version,
                "status": entry.judgement.verdict,
                "rules": entry.rules,
                "header_wrong": 1 if entry.header_wrong else 0,
                "measurement_document": _measurement_document(
                    entry.measurement, credits.get(verification_key(entry.path), ())
                ),
                "findings_document": _findings_document(entry.judgement),
                "verified_at": now,
                "verify_seconds": entry.measurement.seconds,
                "generation": generation,
            }
            for entry in entries
        ]
        session.execute(
            text(
                f"INSERT INTO decode_verifications ({_SAVE_COLUMNS}) VALUES (:normalized_path, "  # nosec B608 # fixed columns, bound values
                ":path, :size_bytes, :modified_time_ns, :verify_version, :status, :rules, "
                ":header_wrong, :measurement_document, :findings_document, :verified_at, "
                ":verify_seconds, :generation) ON CONFLICT(normalized_path) DO UPDATE SET "
                "path = excluded.path, size_bytes = excluded.size_bytes, "
                "modified_time_ns = excluded.modified_time_ns, "
                "verify_version = excluded.verify_version, status = excluded.status, "
                "rules = excluded.rules, header_wrong = excluded.header_wrong, "
                "measurement_document = excluded.measurement_document, "
                "findings_document = excluded.findings_document, "
                "verified_at = excluded.verified_at, verify_seconds = excluded.verify_seconds, "
                "generation = excluded.generation"
            ),
            rows,
        )

    def prune(self) -> int:
        """Remove the results of files no longer in the Library (derived data: such a file is
        verified again should it come back); returns how many."""

        with self._session_factory.begin() as session:
            result = session.execute(
                text(
                    "DELETE FROM decode_verifications WHERE normalized_path NOT IN "
                    "(SELECT normalized_path FROM inventory_records)"
                )
            )
        return int(getattr(result, "rowcount", 0) or 0)

    def rejudge(self, sensitivity: str) -> int:
        """Judge again every row judged under another sensitivity, from its stored measurement
        (no decode), and save it; returns how many rows were judged again. Only a full decode
        run does this (0.8.64: reading the findings judges in memory: :meth:`judged_now`).

        A file with nothing found, one that could not be decoded and one not checked keep their
        verdict under every sensitivity, so they are left as they are (their ``rules`` records
        the sensitivity they were first judged under). Only the rows with findings (worth a look,
        damaged) are judged again, in transactions of :data:`_REJUDGE_CHUNK` rows: at 310,000
        results with about 6,000 such rows, about a second instead of 45 s.

        The row must still have the full decode generation read before judging. A run credit
        or a stream check added meanwhile can stay with that decode if the sensitivity,
        header finding, file identity, version and decode measurements are unchanged. A new
        full save always waits for the next judgement, even if the clock did not advance.

        Review T1008h: each transaction saves only while ``sensitivity`` is the one chosen in it;
        once another is chosen, :class:`SensitivityChanged` (with the rows saved before): the
        caller judges again under the chosen one."""

        constant = ", ".join(f"'{status}'" for status in SENSITIVITY_FREE)
        with self._session_factory() as session:
            stale = [
                _ReadRow(*row)
                for row in session.execute(
                    text(
                        f"SELECT {_READ_COLUMNS} FROM decode_verifications "  # nosec B608 # fixed values
                        f"WHERE rules != :rules AND status NOT IN ({constant})"
                    ),
                    {"rules": sensitivity},
                )
            ]
        changed = 0
        for start in range(0, len(stale), _REJUDGE_CHUNK):
            judged_rows: list[tuple[_ReadRow, Judgement]] = []
            for read in stale[start : start + _REJUDGE_CHUNK]:
                try:
                    measurement = DecodeMeasurement.from_document(json.loads(read.measurement))
                except (TypeError, ValueError):
                    continue
                judged = verdict(measurement, sensitivity, header_wrong=bool(read.header_wrong))
                judged_rows.append((read, judged))
            if not judged_rows:
                continue
            with self._session_factory.begin() as session:
                active = _begin_writing(session)
                if active != sensitivity:
                    raise SensitivityChanged(active, changed)
                for read, judged in judged_rows:
                    changed += self._save_judgement(session, read, judged, sensitivity)
        return changed

    @staticmethod
    def _save_judgement(
        session: Session, read: _ReadRow, judged: Judgement, sensitivity: str
    ) -> int:
        """Save one judgement made again while the row is the one read; else, inside the same
        transaction, merge the stream check alone's addition (see :meth:`rejudge`). 0 or 1."""

        if _update_if_unchanged(session, read, judged, sensitivity):
            return 1
        row = session.execute(
            text(
                f"SELECT {_READ_COLUMNS} FROM decode_verifications "  # nosec B608 # fixed columns
                "WHERE normalized_path = :key"
            ),
            {"key": read.normalized_path},
        ).first()
        if row is None:
            return 0
        current = _ReadRow(*row)
        same_inputs = (
            current.rules,
            bool(current.header_wrong),
            current.verify_version,
            current.size_bytes,
            current.modified_time_ns,
            current.generation,
        ) == (
            read.rules,
            bool(read.header_wrong),
            read.verify_version,
            read.size_bytes,
            read.modified_time_ns,
            read.generation,
        )
        if not same_inputs or current.status in SENSITIVITY_FREE:
            return 0
        try:
            before = json.loads(read.measurement)
            after = json.loads(current.measurement)
            added = DecodeMeasurement.from_document(after)
        except (TypeError, ValueError):
            return 0
        if _without_credit(read.measurement) == _without_credit(current.measurement):
            # Review T1008l: only a credit changed meanwhile (no result): the judgement stands.
            return int(_update_if_unchanged(session, current, judged, sensitivity))
        if (
            before.get("stream_state") is not None
            or added.stream_state is None
            or _decode_part(before) != _decode_part(after)
        ):
            return 0
        merged = with_stream_findings(judged, added)
        return int(_update_if_unchanged(session, current, merged, sensitivity))

    def judged_now(
        self, sensitivity: str, *, session: Session | None = None, keys: set[str] | None = None
    ) -> dict[str, tuple[StoredVerification, Judgement]]:
        """0.8.64 (review T1008f): the current Library files whose result (with findings) was
        judged under another sensitivity, judged under ``sensitivity`` in memory, by normalized
        path (also where the verdict stays the same). Nothing is written: reading the findings
        shows the chosen sensitivity, and a full decode run saves it (:meth:`rejudge`), so no
        read puts a file on hold."""

        if session is None:
            with self._session_factory() as own:
                return self.judged_now(sensitivity, session=own, keys=keys)
        constant = ", ".join(f"'{status}'" for status in SENSITIVITY_FREE)
        parameters = {"rules": sensitivity}
        named = _findings_filter(keys, parameters)
        rows = session.execute(
            text(
                f"SELECT {', '.join('v.' + name.strip() for name in _COLUMNS.split(','))} "  # nosec B608 # fixed SQL, bound values
                f"FROM decode_verifications AS v {_current_join()} "
                f"WHERE v.rules != :rules AND v.status NOT IN ({constant}) {named}"
            ),
            parameters,
        )
        found = [stored for row in rows if (stored := _row(tuple(row))) is not None]
        return {
            row.normalized_path: (
                row,
                verdict(row.measurement, sensitivity, header_wrong=row.header_wrong),
            )
            for row in found
        }

    def judged_page(
        self,
        judged: Mapping[str, tuple[StoredVerification, Judgement]],
        statuses: Sequence[str],
        *,
        limit: int,
        offset: int = 0,
        sensitivity: str | None = None,
        session: Session | None = None,
        keys: set[str] | None = None,
    ) -> tuple[list[StoredVerification], int]:
        """:meth:`page` with the files of :meth:`judged_now` under their new verdict (in memory):
        a file that leaves ``statuses`` is not listed, one that joins them is. Such a row names
        ``sensitivity`` (the one that made its verdict); read in ``session`` when given, the
        snapshot :meth:`judged_now` read."""

        moved = {
            key: replace(
                row,
                status=new.verdict,
                judgement=new,
                rules=row.rules if sensitivity is None else sensitivity,
            )
            for key, (row, new) in judged.items()
        }
        wanted = set(statuses)
        # Enough of the stored list that the rows judged out of it cannot shorten the page.
        base, base_total = self.page(
            statuses, limit=offset + limit + len(moved), offset=0, session=session, keys=keys
        )
        kept = [moved.get(row.normalized_path, row) for row in base]
        joined = [moved[key] for key, (row, _new) in judged.items() if row.status not in wanted]
        rows = sorted(
            (row for row in (*kept, *joined) if row.status in wanted),
            key=lambda row: row.normalized_path,
        )
        left = sum(
            1 for row, new in judged.values() if row.status in wanted and new.verdict not in wanted
        )
        total = base_total - left + sum(1 for row in joined if row.status in wanted)
        return rows[offset : offset + limit], total

    def findings_view(
        self,
        sensitivity: str,
        statuses: Sequence[str],
        *,
        limit: int,
        offset: int = 0,
        keys: set[str] | None = None,
        include_summary: bool = True,
    ) -> tuple[list[StoredVerification], int, dict[str, Any], dict[str, str]]:
        """0.8.64 (review T1008g): what ``library.decode_verify.findings`` shows, read from one
        snapshot (one read transaction): the page of ``statuses``, its total and the summary,
        each result judged under ``sensitivity`` (in memory, :meth:`judged_now`), and the saved
        sensitivity of each result judged so. Writes nothing."""

        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN")
            # Coverage always describes the Library. Subsequent pages need only
            # the judgements for their own files, including changes of verdict.
            judged = self.judged_now(
                sensitivity, session=session, keys=None if include_summary else keys
            )
            summary = summary_in(session) if include_summary else {}
            if include_summary and judged:
                summary = judged_summary(summary, judged)
            if keys is not None and include_summary:
                judged = {key: judged[key] for key in keys if key in judged}
            if judged:
                rows, total = self.judged_page(
                    judged,
                    statuses,
                    limit=limit,
                    offset=offset,
                    sensitivity=sensitivity,
                    session=session,
                    keys=keys,
                )
            else:
                rows, total = self.page(
                    statuses, limit=limit, offset=offset, session=session, keys=keys
                )
        saved = {key: row.rules for key, (row, _new) in judged.items()}
        return rows, total, summary, saved

    def damage_counts(self) -> dict[str, int]:
        """:func:`damage_counts_in`."""

        with self._session_factory() as session:
            return damage_counts_in(session)

    def glitch_count(self) -> int:
        """:func:`glitch_count_in`."""

        with self._session_factory() as session:
            return glitch_count_in(session)

    def glitch_recheck_keys(self) -> frozenset[str]:
        """0.8.64: the normalized paths whose stored result the audit measures again for the
        stream check (``domain/decode_verify.due_for_glitch_check``, in SQL): an MP3 decoded by
        the earlier version whose decode logged warnings; also one whose stream could not be read
        for the check (``stream_state`` ``unread``). One pass over the result documents."""

        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        "SELECT normalized_path FROM decode_verifications "
                        "WHERE (verify_version = :earlier "
                        "AND json_valid(measurement_document) "
                        "AND json_extract(measurement_document, '$.status') = 'decoded' "
                        "AND json_extract(measurement_document, '$.codec') = 'mp3' "
                        "AND json_extract(measurement_document, '$.stream_state') IS NULL "
                        "AND COALESCE(json_extract(measurement_document, '$.decode_warnings'), 0) "
                        ">= :minimum) OR (measurement_document LIKE '%\"unread\"%' "
                        "AND json_valid(measurement_document) "
                        "AND json_extract(measurement_document, '$.stream_state') = 'unread')"
                    ),
                    {"earlier": EARLIER_VERSION, "minimum": RECHECK_MIN_WARNINGS},
                )
            )

    def crc_recheck_keys(self) -> frozenset[str]:
        """0.8.64: the normalized paths whose stored result the audit measures again for the
        checksum study (``domain/decode_verify.due_for_crc_check``, in SQL): a decoded MP3 with
        CRC mismatch errors whose document has no ``stream_state`` (measured before the study,
        whatever its version). The text match first: a few hundred rows reach the JSON."""

        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        "SELECT normalized_path FROM decode_verifications "
                        "WHERE measurement_document LIKE '%crc_mismatch%' "
                        "AND json_valid(measurement_document) "
                        "AND json_type(measurement_document, '$.stream_state') IS NULL "
                        "AND json_extract(measurement_document, '$.status') = 'decoded' "
                        "AND json_extract(measurement_document, '$.codec') = 'mp3'"
                    )
                )
            )

    def judged_under_other_keys(self, sensitivity: str) -> frozenset[str]:
        """Review T1008h: the results with findings judged under another sensitivity than
        ``sensitivity`` (those :meth:`rejudge` takes), by normalized path."""

        constant = ", ".join(f"'{status}'" for status in SENSITIVITY_FREE)
        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        "SELECT normalized_path FROM decode_verifications "  # nosec B608 # fixed values
                        f"WHERE rules != :rules AND status NOT IN ({constant})"
                    ),
                    {"rules": sensitivity},
                )
            )

    def stream_check_candidates(self) -> list[tuple[str, str, int, int]]:
        """0.8.64: the current Library files whose result the stream check alone takes
        (``domain/decode_verify.due_for_stream_check``, in SQL): (normalized path, path, size,
        modification time), by normalized path. A text match first: the JSON is read only for
        the MP3 rows."""

        with self._session_factory() as session:
            rows = [
                (str(key), str(path), int(size), int(mtime))
                for key, path, size, mtime in session.execute(
                    text(
                        "SELECT v.normalized_path, i.path, v.size_bytes, v.modified_time_ns "  # nosec B608 # fixed SQL
                        f"FROM decode_verifications AS v {_current_join()} "
                        f"WHERE {_DECODED_SQL} "
                        """AND v.measurement_document LIKE '%"codec": "mp3"%' """
                        "AND json_valid(v.measurement_document) "
                        "AND json_extract(v.measurement_document, '$.status') = 'decoded' "
                        "AND json_extract(v.measurement_document, '$.codec') = 'mp3' "
                        "AND json_extract(v.measurement_document, '$.error') IS NULL "
                        "AND json_extract(v.measurement_document, '$.stream_state') IS NULL "
                        "ORDER BY v.normalized_path"
                    )
                )
            ]
        due = self.crc_recheck_keys()
        return [row for row in rows if row[0] not in due]

    def save_stream_checks(
        self, entries: Sequence[VerificationEntry], checked_at: str, *, settled: int = 0
    ) -> list[VerificationEntry]:
        """:meth:`put_stream_checks`, and the entries it saved."""

        self._saved = []
        self.put_stream_checks(entries, checked_at, **({"settled": settled} if settled else {}))
        return list(self._saved)

    def put_stream_checks(
        self, entries: Sequence[VerificationEntry], checked_at: str, *, settled: int = 0
    ) -> int:
        """0.8.64: record what the stream check alone found beside the stored decode result of
        each entry: its measurement with the stream fields, and its saved judgement with the
        stream's findings added; its version and its verification time are kept. Only a row still
        about the same bytes, the same decode measurement and the same header finding, and still
        without a stream check, is changed (a full check that stored its result meanwhile is
        kept). Returns how many (which: :meth:`save_stream_checks`).

        Review T1008h: only under the sensitivity chosen in the transaction: every entry's
        ``rules`` is the chosen one (else :class:`SensitivityChanged`, nothing saved), and so is
        the row's, unless its verdict is one no sensitivity changes (nothing found: its rules
        become the chosen ones). A row with findings judged under other rules is left for the
        next judgement made again. The row is read and written under the write lock.

        Review T1008j: also only while the file's Library row is still the walked bytes' (it
        left the Library or was scanned again meanwhile: nothing saved). The files left out,
        with why: :attr:`refused`."""

        saved: list[VerificationEntry] = []
        self._saved = saved
        refused: dict[str, str] = {}
        self.refused = refused
        if not entries and not settled:
            return 0
        rows: list[tuple[VerificationEntry, dict[str, Any]]] = []
        documents: dict[str, dict[str, Any]] = {}
        for entry in entries:
            document = entry.measurement.document()
            document["stream_checked_by"] = "stream_pass"
            document["stream_checked_at"] = checked_at
            documents[verification_key(entry.path)] = document
            rows.append(
                (
                    entry,
                    {
                        "key": verification_key(entry.path),
                        "size": int(entry.size_bytes),
                        "mtime": int(entry.modified_time_ns),
                        "version": entry.measurement.version,
                        "status": entry.judgement.verdict,
                        "rules": entry.rules,
                        "findings": _findings_document(entry.judgement),
                        "no_result": NO_RESULT,
                    },
                )
            )
        with self._session_factory.begin() as session:
            active = _begin_writing(session)
            if any(entry.rules != active for entry, _row in rows):
                raise SensitivityChanged(active)
            library = _library_rows(session, [row["key"] for _entry, row in rows])
            for entry, row in rows:
                scanned = library.get(row["key"])
                if scanned is None or scanned[:2] != (row["size"], row["mtime"]):
                    refused[row["key"]] = LEFT_LIBRARY if scanned is None else RESCANNED
                    continue
                if scanned[2] != bool(entry.header_wrong):
                    # Review T1008l: the decode was judged with another header finding than the
                    # Library's now: the walk is not saved beside it; a full check takes it.
                    refused[row["key"]] = HEADER_CHANGED
                    continue
                current = session.execute(
                    text(
                        "SELECT measurement_document, header_wrong, rules, status "
                        "FROM decode_verifications WHERE normalized_path = :key "
                        "AND size_bytes = :size AND modified_time_ns = :mtime "
                        "AND verify_version = :version AND status <> :no_result"
                    ),
                    row,
                ).first()
                if current is None:
                    # Review T1008n: no result of the walked bytes: not a walk another check
                    # settled, so it counts for nothing and the file is walked again.
                    refused[row["key"]] = CHANGED_DURING_CHECK
                    continue
                try:
                    stored = DecodeMeasurement.from_document(json.loads(current[0]))
                except (TypeError, ValueError):
                    refused[row["key"]] = NOT_CURRENT
                    continue
                if stored.stream_state is not None:
                    refused[row["key"]] = NOT_CURRENT  # a full check walked it meanwhile
                    continue
                if bool(current[1]) != bool(entry.header_wrong) or _decode_part(
                    stored.document()
                ) != _decode_part(entry.measurement.document()):
                    # Review T1008m: a newer decode of the same bytes without a stream check came
                    # first: the walk settles nothing, and the file is walked again.
                    refused[row["key"]] = NEWER_DECODE
                    continue
                if current[2] != active and current[3] not in SENSITIVITY_FREE:
                    refused[row["key"]] = OTHER_RULES
                    continue
                # Review T1008l: the runs that counted these bytes stay, with this one.
                read = json.loads(current[0])
                credited = _credited_in(read) if isinstance(read, dict) else ()
                row["measurement"] = _serialized(
                    documents[row["key"]],
                    _with_credit(credited, self.tag, _finished_runs(session, credited)),
                )
                result = session.execute(
                    text(
                        "UPDATE decode_verifications SET status = :status, rules = :rules, "
                        "measurement_document = :measurement, findings_document = :findings "
                        "WHERE normalized_path = :key"
                    ),
                    row,
                )
                if int(getattr(result, "rowcount", 0) or 0):
                    saved.append(entry)
                else:
                    refused[row["key"]] = NOT_CURRENT
            if self.after_save is not None:
                # Review T1008m: the walks saved, and the files they settled without a save (a
                # full check walked them first): what the run counts of this batch.
                walked_first = sum(1 for why in refused.values() if why == NOT_CURRENT)
                self.after_save(session, len(saved) + settled + walked_first)
        return len(saved)

    def recheck_reasons(self) -> dict[str, str]:
        """0.8.64: every stored result measured again although current, by normalized path, with
        why: ``glitch`` (the stream check) or ``checksum`` (the checksum study; also when the
        stream check would take it, one decode measures both); review T1008l: or ``header``
        (judged with another header finding than the Library's now: :meth:`header_recheck_keys`)
        or ``duration`` (the old reader lost the header: :meth:`duration_recheck_keys`)."""

        reasons = dict.fromkeys(self.glitch_recheck_keys(), "glitch")
        reasons.update(dict.fromkeys(self.crc_recheck_keys(), "checksum"))
        reasons.update(dict.fromkeys(self.header_recheck_keys(), "header"))
        reasons.update(dict.fromkeys(self.duration_recheck_keys(), "duration"))
        return reasons

    def duration_recheck_keys(self, keys: Iterable[str] | None = None) -> frozenset[str]:
        """Earlier Verified results that lost the header in a container we can now read.

        A missing codec *and* length distinguish a failed header read from a live stream
        that gave no length. Filter the path index first, so only the relevant files need
        their documents read. Named Verify can include files outside the Library.
        """

        named = (
            "" if keys is None else " AND normalized_path IN (SELECT value FROM json_each(:keys))"
        )
        params: dict[str, Any] = {"versions": json.dumps(BEFORE_DECLARED_LENGTH)}
        if keys is not None:
            params["keys"] = json.dumps(sorted(set(keys)))
        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        "SELECT normalized_path FROM decode_verifications "  # nosec B608 # fixed SQL
                        "INDEXED BY sqlite_autoindex_decode_verifications_1 "
                        "WHERE (lower(substr(normalized_path, -3)) = '.wv' "
                        "OR lower(substr(normalized_path, -4)) IN ('.mka', '.mkv') "
                        "OR lower(substr(normalized_path, -5)) = '.webm') "
                        "AND verify_version IN (SELECT value FROM json_each(:versions)) "
                        "AND status = 'verified' AND json_valid(measurement_document) "
                        "AND json_extract(measurement_document, '$.status') = 'decoded' "
                        "AND json_extract(measurement_document, '$.codec') IS NULL "
                        "AND json_extract(measurement_document, '$.header_seconds') IS NULL"
                        f"{named}"
                    ),
                    params,
                )
            )

    def header_recheck_keys(self, keys: Iterable[str] | None = None) -> frozenset[str]:
        """Review T1008l: the current Library files whose result was judged with another header
        finding than the Library row's now (the integrity audit found the header length wrong
        since, or no longer): the full check measures them again (``header``), and the glitch
        check alone leaves them to it. Only the rows either side flags are read. Review T1008t:
        ``keys`` (verification keys) limits it to those files (the named Verify's)."""

        currency = ", ".join(f"i.{column}" for column in HEADER_CURRENCY)
        named = (
            "" if keys is None else " AND v.normalized_path IN (SELECT value FROM json_each(:keys))"
        )
        params: dict[str, Any] = {"pattern": f"%{DURATION_HEADER_CODE}%"}
        if keys is not None:
            params["keys"] = json.dumps(sorted(set(keys)))
        with self._session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT v.normalized_path, v.header_wrong, i.audio_integrity_findings, "  # nosec B608 # fixed SQL
                    f"{currency} FROM decode_verifications AS v {_current_join()} "
                    "WHERE (v.header_wrong <> 0 OR i.audio_integrity_findings LIKE :pattern)"
                    f"{named}"
                ),
                params,
            ).all()
        # Review T1008s: compared with today's audit's finding only (current_header_wrong).
        return frozenset(
            str(row[0])
            for row in rows
            if bool(row[1]) != current_header_wrong(row[2], tuple(row[3:]))
        )

    def has_results(self) -> bool:
        """Whether a current Library file was decoded to its end (one indexed read): Home's
        Library quality shows the check under All good only then (0.8.59; 0.8.64: a current
        result, not any stored row)."""

        decoded = ", ".join(f"'{status}'" for status in VERDICTS if status not in _NOT_DECODED)
        with self._session_factory() as session:
            return (
                session.execute(
                    text(
                        f"SELECT 1 FROM decode_verifications AS v {_current_join()} "  # nosec B608 # fixed SQL
                        f"WHERE v.status IN ({decoded}) LIMIT 1"
                    )
                ).first()
                is not None
            )

    def summary(self) -> dict[str, Any]:
        """How the current Library stands (:func:`summary_in`)."""

        with self._session_factory() as session:
            return summary_in(session)

    def page(
        self,
        statuses: Sequence[str],
        *,
        limit: int,
        offset: int = 0,
        session: Session | None = None,
        unfingerprinted_only: bool = False,
        keys: set[str] | None = None,
    ) -> tuple[list[StoredVerification], int]:
        """Page current Library files with any of the given verdicts, with their total count.

        A caller may share a session for related reads. Unreadable files excludes the
        successful fingerprints; the full-decode findings still show every verdict.
        """

        if not statuses:
            return [], 0
        if session is None:
            with self._session_factory() as own:
                return self.page(
                    statuses,
                    limit=limit,
                    offset=offset,
                    session=own,
                    unfingerprinted_only=unfingerprinted_only,
                    keys=keys,
                )
        parameters: dict[str, Any] = {f"s{index}": value for index, value in enumerate(statuses)}
        placeholders = ", ".join(f":s{index}" for index in range(len(statuses)))
        parameters.update({"limit": int(limit), "offset": int(offset)})
        fingerprint_filter = "AND i.fingerprint_state <> 'ready'" if unfingerprinted_only else ""
        named = _findings_filter(keys, parameters)
        # With named files, disqualify the status index in SQLite. Looking up every
        # verified file before testing membership makes even one song cost a full pass.
        status = "+v.status" if keys is not None else "v.status"
        where = f"WHERE {status} IN ({placeholders}) {fingerprint_filter} {named}"
        total = int(
            session.execute(
                text(
                    f"SELECT COUNT(*) FROM decode_verifications AS v {_current_join()} "  # nosec B608 # fixed SQL, bound values
                    f"{where}"
                ),
                parameters,
            ).scalar_one()
            or 0
        )
        rows = session.execute(
            text(
                f"SELECT {', '.join('v.' + name.strip() for name in _COLUMNS.split(','))} "  # nosec B608 # fixed SQL, bound values
                f"FROM decode_verifications AS v {_current_join()} "
                f"{where} "
                "ORDER BY v.normalized_path LIMIT :limit OFFSET :offset"
            ),
            parameters,
        )
        found = [stored for row in rows if (stored := _row(tuple(row))) is not None]
        return found, total

    def damaged_keys(self) -> frozenset[str]:
        """The normalized paths of the current Library files the decode found damaged or could
        not decode."""

        quoted = ", ".join(f"'{value}'" for value in sorted(DAMAGE_VERDICTS))
        with self._session_factory() as session:
            return frozenset(
                str(key)
                for (key,) in session.execute(
                    text(
                        f"SELECT v.normalized_path FROM decode_verifications AS v "  # nosec B608 # fixed SQL
                        f"{_current_join()} WHERE v.status IN ({quoted})"
                    )
                )
            )


__all__ = [
    "CHANGED_DURING_CHECK",
    "CREDITED_WHEN_REFUSED",
    "CREDIT_TAG",
    "DECODED_NOT_FULLY_CHECKED",
    "GLITCH_PATTERN",
    "HEADER_CHANGED",
    "KEPT_MORE_CAUTIOUS",
    "LEFT_LIBRARY",
    "MAX_DOCUMENT_BYTES",
    "NEEDS_SCAN",
    "NEWER_DECODE",
    "NEWER_RESULT",
    "NOT_CURRENT",
    "OTHER_RULES",
    "RESCANNED",
    "RUN_TAG",
    "SENSITIVITY_FREE",
    "DecodeVerifyStore",
    "Observed",
    "SensitivityChanged",
    "StoredVerification",
    "VerificationEntry",
    "chosen_sensitivity",
    "counts_in",
    "damage_counts_in",
    "glitch_count_in",
    "glitch_phrase",
    "glitch_phrases_in",
    "glitch_sql",
    "summary_in",
    "verification_key",
]
