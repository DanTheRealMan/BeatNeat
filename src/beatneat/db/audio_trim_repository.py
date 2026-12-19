"""The measured edges of each file and the cuts proposed from them (0.9.1).

Both tables are derived facts bound to one snapshot of a file, its size and modification time.
:class:`AudioTrimRepository` reads a row only for the file the Library knows now, and saves one
only while the Library still knows the file that was read. A finding whose file has changed since,
or whose other copy is gone, is never offered: :meth:`AudioTrimRepository.page` leaves it out of
the new ones, and calls it trimmed when the file has just the length the cut would have left.

A dismissal belongs to the audio (``audio_identity``), not to the file's name or time: the same
sound under another name or with other tags stays dismissed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from typing import Any, Final, Literal, get_args

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.models import InventoryRecordModel
from beatneat.domain.trim_evidence import TrimConfidence, TrimOffer

type FindingState = Literal["new", "dismissed", "trimmed"]
FINDING_STATES: Final[tuple[str, ...]] = get_args(FindingState.__value__)
type ScanState = Literal["read", "unreadable", "failed"]

_BATCH: Final = 350
# As the partial index ``ix_audio_trim_scans_not_read`` has it, so that it is used.
_NOT_READ: Final = sa.text("audio_trim_scans.state <> 'read'")
_UNAVAILABLE: Final = ("unavailable", "missing", "error")
# A trimmed MP3 can be up to a frame longer than the cut.
_TRIMMED_WITHIN_SECONDS: Final = 0.25

_scans = sa.table(
    "audio_trim_scans",
    sa.column("normalized_path", sa.Text),
    sa.column("size_bytes", sa.BigInteger),
    sa.column("modified_time_ns", sa.BigInteger),
    sa.column("scan_version", sa.Integer),
    sa.column("state", sa.String),
    sa.column("edges_document", sa.Text),
    sa.column("exact_document", sa.Text),
    sa.column("scanned_at", sa.String),
)
_findings = sa.table(
    "audio_trim_findings",
    sa.column("id", sa.Integer),
    sa.column("normalized_path", sa.Text),
    sa.column("path", sa.Text),
    sa.column("size_bytes", sa.BigInteger),
    sa.column("modified_time_ns", sa.BigInteger),
    sa.column("sample_rate", sa.Integer),
    sa.column("total_samples", sa.BigInteger),
    sa.column("keep_from", sa.BigInteger),
    sa.column("keep_to", sa.BigInteger),
    sa.column("start_reason", sa.String),
    sa.column("end_reason", sa.String),
    sa.column("confidence", sa.String),
    sa.column("offer", sa.String),
    sa.column("copy_path", sa.Text),
    sa.column("copy_normalized_path", sa.Text),
    sa.column("audio_identity", sa.String),
    sa.column("evidence_document", sa.Text),
    sa.column("state", sa.String),
    sa.column("found_at", sa.String),
    sa.column("state_changed_at", sa.String),
)
_inventory = InventoryRecordModel
_copy = aliased(InventoryRecordModel)
_WITH_LIBRARY = sa.outerjoin(
    _findings, _inventory, _inventory.normalized_path == _findings.c.normalized_path
)


@dataclass(frozen=True, slots=True)
class FileKey:
    """One snapshot of a Library file."""

    normalized_path: str
    size_bytes: int
    modified_time_ns: int


@dataclass(frozen=True, slots=True)
class StoredScan:
    """What was measured for one snapshot: the quick look at both edges, and the exact
    measurement once one was needed. ``failed``: nothing, for a reason that may have passed."""

    key: FileKey
    state: ScanState
    edges: Mapping[str, Any]
    exact: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class NewFinding:
    """One proposal to save. ``identity`` names its audio; ``copy_path`` and ``copy_key`` are the
    copy it was lined up with."""

    key: FileKey
    path: str
    sample_rate: int
    total_samples: int
    keep_from: int
    keep_to: int
    start_reason: str | None
    end_reason: str | None
    confidence: TrimConfidence
    offer: TrimOffer
    identity: str
    copy_path: str | None = None
    copy_key: str | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _text(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=True, separators=(",", ":"))


def _document(value: object) -> dict[str, Any]:
    try:
        found = json.loads(str(value))
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


class AudioTrimRepository:
    """Both tables, for one session. The caller owns the transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # -- the measured edges ------------------------------------------------------------------

    def scans(self, keys: Iterable[FileKey], *, version: int) -> dict[str, StoredScan]:
        """The measurements of exactly these snapshots, by normalized path. A failed read is
        none."""

        wanted = {key.normalized_path: key for key in keys}
        found: dict[str, StoredScan] = {}
        for batch in batched(wanted, _BATCH):
            rows = self._session.execute(
                sa.select(_scans).where(
                    _scans.c.normalized_path.in_(batch),
                    _scans.c.scan_version == version,
                    _scans.c.state != "failed",
                )
            )
            for row in rows:
                key = FileKey(row.normalized_path, row.size_bytes, row.modified_time_ns)
                if wanted[row.normalized_path] != key:
                    continue
                exact = None if row.exact_document is None else _document(row.exact_document)
                found[key.normalized_path] = StoredScan(
                    key, row.state, _document(row.edges_document), exact or None
                )
        return found

    def save_scans(self, scans: Iterable[StoredScan], *, version: int) -> int:
        """Keep these measurements; one whose file the Library no longer knows is left out."""

        saved = 0
        for scan in scans:
            values = {
                "normalized_path": scan.key.normalized_path,
                "size_bytes": scan.key.size_bytes,
                "modified_time_ns": scan.key.modified_time_ns,
                "scan_version": version,
                "state": scan.state,
                "edges_document": _text(scan.edges),
                "exact_document": None if scan.exact is None else _text(scan.exact),
                "scanned_at": _now(),
            }
            if not self._known(scan.key):
                continue
            statement = insert(_scans).values(**values)
            self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[_scans.c.normalized_path],
                    set_={
                        name: value for name, value in values.items() if name != "normalized_path"
                    },
                )
            )
            saved += 1
        return saved

    def not_read(self) -> list[int]:
        """The Library's ids of the files the last look at them could not read."""

        return list(
            self._session.scalars(
                sa.select(_inventory.id)
                .select_from(
                    sa.join(
                        _scans, _inventory, _inventory.normalized_path == _scans.c.normalized_path
                    )
                )
                .where(
                    _NOT_READ,
                    _inventory.size_bytes == _scans.c.size_bytes,
                    _inventory.modified_time_ns == _scans.c.modified_time_ns,
                    _inventory.status.not_in(_UNAVAILABLE),
                )
                .order_by(_scans.c.normalized_path)
            )
        )

    def _known(self, key: FileKey) -> bool:
        return bool(
            self._session.scalar(
                sa.select(
                    sa.exists().where(
                        _inventory.normalized_path == key.normalized_path,
                        _inventory.size_bytes == key.size_bytes,
                        _inventory.modified_time_ns == key.modified_time_ns,
                        _inventory.status.not_in(_UNAVAILABLE),
                    )
                )
            )
        )

    # -- the findings ------------------------------------------------------------------------

    def save_findings(
        self, looked_at: Iterable[FileKey], findings: Iterable[NewFinding]
    ) -> tuple[int, int]:
        """Replace what is proposed for ``looked_at`` with ``findings``: (new, kept dismissed).

        A dismissed finding of the same file or the same audio stays dismissed, whatever the
        settings are now. A new one whose file has nothing to propose any more goes, unless the
        file was trimmed as it proposed: then it stays as a record of that."""

        by_path = {finding.key.normalized_path: finding for finding in findings}
        paths = [key.normalized_path for key in looked_at]
        earlier: dict[str, sa.Row[Any]] = {}
        trimmed = _state("trimmed")
        for batch in batched(paths, _BATCH):
            for row in self._session.execute(
                sa.select(
                    _findings.c.normalized_path,
                    _findings.c.size_bytes,
                    _findings.c.modified_time_ns,
                    _findings.c.state,
                    _findings.c.audio_identity,
                    trimmed.label("trimmed"),
                )
                .select_from(_WITH_LIBRARY)
                .where(_findings.c.normalized_path.in_(batch))
            ):
                earlier[row.normalized_path] = row
        new = dismissed = 0
        for path in paths:
            finding = by_path.get(path)
            before = earlier.get(path)
            if finding is None:
                here = _findings.c.normalized_path == path
                if before is not None and before.trimmed:
                    if before.state != "trimmed":
                        self._session.execute(
                            sa.update(_findings)
                            .where(here)
                            .values(state="trimmed", state_changed_at=_now())
                        )
                elif before is not None and before.state != "dismissed":
                    self._session.execute(sa.delete(_findings).where(here))
                continue
            if not self._known(finding.key):
                continue
            put_aside = (
                before is not None
                and before.state == "dismissed"
                and (
                    before.audio_identity == finding.identity
                    or (before.size_bytes, before.modified_time_ns)
                    == (finding.key.size_bytes, finding.key.modified_time_ns)
                )
            ) or self._moved_dismissal(finding)
            dismissed += put_aside
            new += not put_aside
            self._save(finding, "dismissed" if put_aside else "new")
        return new, dismissed

    def _moved_dismissal(self, finding: NewFinding) -> bool:
        """Whether this audio was dismissed under a name it no longer has. That record moves
        with the file."""

        left = [
            row.id
            for row in self._session.execute(
                sa.select(_findings.c.id, _current().label("current"))
                .select_from(_WITH_LIBRARY)
                .where(
                    _findings.c.audio_identity == finding.identity,
                    _findings.c.state == "dismissed",
                    _findings.c.normalized_path != finding.key.normalized_path,
                )
            )
            if not row.current
        ]
        if left:
            self._session.execute(sa.delete(_findings).where(_findings.c.id.in_(left)))
        return bool(left)

    def _save(self, finding: NewFinding, state: str) -> None:
        now = _now()
        values = {
            "normalized_path": finding.key.normalized_path,
            "path": finding.path,
            "size_bytes": finding.key.size_bytes,
            "modified_time_ns": finding.key.modified_time_ns,
            "sample_rate": finding.sample_rate,
            "total_samples": finding.total_samples,
            "keep_from": finding.keep_from,
            "keep_to": finding.keep_to,
            "start_reason": finding.start_reason,
            "end_reason": finding.end_reason,
            "confidence": finding.confidence,
            "offer": finding.offer,
            "copy_path": finding.copy_path,
            "copy_normalized_path": finding.copy_key,
            "audio_identity": finding.identity,
            "evidence_document": _text(finding.evidence),
            "state": state,
            "found_at": now,
            "state_changed_at": now,
        }
        statement = insert(_findings).values(**values)
        self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[_findings.c.normalized_path],
                set_={name: value for name, value in values.items() if name != "normalized_path"},
            )
        )

    def set_state(self, ids: Sequence[int], state: FindingState) -> int:
        """Dismiss findings, or bring dismissed ones back; the number changed."""

        changed = 0
        for batch in batched(dict.fromkeys(ids), _BATCH):
            result = self._session.execute(
                sa.update(_findings)
                .where(_findings.c.id.in_(batch), _findings.c.state != state)
                .values(state=state, state_changed_at=_now())
            )
            changed += int(getattr(result, "rowcount", 0) or 0)
        return changed

    def measured(self) -> tuple[int, int]:
        """How many files the last runs read, whatever was found, and how many of the Library's
        files they could not read."""

        every = self._session.scalar(sa.select(sa.func.count()).select_from(_scans)) or 0
        not_read = self._session.scalar(
            sa.select(sa.func.count()).select_from(_scans).where(_NOT_READ)
        )
        return int(every) - int(not_read or 0), len(self.not_read())

    def page(
        self,
        *,
        limit: int,
        offset: int,
        state: FindingState = "new",
        reasons: Sequence[str] = (),
        confidences: Sequence[str] = (),
        ids: Sequence[int] = (),
    ) -> tuple[list[dict[str, Any]], int, dict[str, dict[str, int]]]:
        """One page of findings by path, how many there are, and the counts of every reason and
        confidence in the same state."""

        here = _state(state)
        where: list[ColumnElement[bool]] = [here]
        if reasons:
            wanted: list[ColumnElement[bool]] = [
                _findings.c.start_reason.in_(reasons),
                _findings.c.end_reason.in_(reasons),
            ]
            if "compare" in reasons:
                wanted.append(_findings.c.offer == "compare")
            where.append(sa.or_(*wanted))
        if confidences:
            where.append(_findings.c.confidence.in_(confidences))
        if ids:
            where.append(_findings.c.id.in_(list(ids)))
        source = _WITH_LIBRARY
        rows = self._session.execute(
            sa.select(
                _findings,
                _inventory.id.label("track_id"),
                _inventory.title,
                _inventory.artist,
                _inventory.album,
                _current().label("current"),
            )
            .select_from(source)
            .where(*where)
            .order_by(_findings.c.normalized_path)
            .limit(limit)
            .offset(offset)
        ).all()
        total = int(
            self._session.scalar(sa.select(sa.func.count()).select_from(source).where(*where)) or 0
        )
        counts: dict[str, dict[str, int]] = {"reasons": {}, "confidences": {}}
        for start, end, offer, confidence, count in self._session.execute(
            sa.select(
                _findings.c.start_reason,
                _findings.c.end_reason,
                _findings.c.offer,
                _findings.c.confidence,
                sa.func.count(),
            )
            .select_from(source)
            .where(here)
            .group_by(
                _findings.c.start_reason,
                _findings.c.end_reason,
                _findings.c.offer,
                _findings.c.confidence,
            )
        ):
            names = {start, end} - {None}
            if offer == "compare":
                names.add("compare")
            for name in names:
                counts["reasons"][name] = counts["reasons"].get(name, 0) + count
            counts["confidences"][confidence] = counts["confidences"].get(confidence, 0) + count
        items = []
        for row in rows:
            item = dict(row._mapping)
            item["evidence"] = _document(item.pop("evidence_document"))
            item["state"] = state
            item["current"] = bool(item["current"])
            for name in ("normalized_path", "copy_normalized_path", "audio_identity"):
                item.pop(name)
            items.append(item)
        return items, total, counts


def _current() -> ColumnElement[bool]:
    """The Library still knows the file the finding was made for."""

    return sa.and_(
        _inventory.id.is_not(None),
        _inventory.size_bytes == _findings.c.size_bytes,
        _inventory.modified_time_ns == _findings.c.modified_time_ns,
        _inventory.status.not_in(_UNAVAILABLE),
    )


def _state(state: FindingState) -> ColumnElement[bool]:
    """The findings in ``state``. A new one is of the current file, one whose trim was undone
    too, and its other copy is still there; a changed file that is now as long as the cut would
    have left it was trimmed, whether or not that was noted."""

    if state == "dismissed":
        return sa.and_(_findings.c.state == "dismissed", _current())
    if state == "new":
        return sa.and_(
            _findings.c.state.in_(("new", "trimmed")),
            _current(),
            sa.or_(
                _findings.c.copy_normalized_path.is_(None),
                sa.exists().where(
                    _copy.normalized_path == _findings.c.copy_normalized_path,
                    _copy.status.not_in(_UNAVAILABLE),
                ),
            ),
        )
    left = (_findings.c.keep_to - _findings.c.keep_from) * 1.0 / _findings.c.sample_rate
    return sa.and_(
        # Something was to be cut.
        sa.or_(_findings.c.start_reason.is_not(None), _findings.c.end_reason.is_not(None)),
        _inventory.id.is_not(None),
        sa.not_(_current()),
        sa.or_(
            _findings.c.state == "trimmed",
            sa.func.abs(_inventory.duration_seconds - left) <= _TRIMMED_WITHIN_SECONDS,
        ),
    )


__all__ = [
    "FINDING_STATES",
    "AudioTrimRepository",
    "FileKey",
    "FindingState",
    "NewFinding",
    "ScanState",
    "StoredScan",
]
