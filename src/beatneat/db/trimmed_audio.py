"""What the Library knows about a song whose audio changed, and after the Undo (0.9.1).

Everything that compares or identifies by fingerprint reads a record's link to its fingerprint row
(``current_fingerprint_id``), so it must be the audio that is there now, or nothing. Most lossless
repairs keep the audio and the link. Two do not: a trim, and audio taken from a better backup copy
(``same_recording``).

**After a trim**

* The new fingerprint gets its own row and the record links to it. Without one (fpcalc failed) the
  record has no fingerprint and no link, and is fingerprinted like a new file.
* An approval that stands on exactly the file as it was stays: what the song is does not change
  with a cut. Its research run moves to the new file and fingerprint. Without a fingerprint it
  moves to the row that stands for a file fpcalc cannot read, and the fingerprint counts as failed:
  fingerprinted like a new file, the record would lose its approval.
* Any other research run stays what it was, evidence about the old audio, and is no longer current.
  A settled identification is carried, as through every write of BeatNeat's own
  (``db/identification_carry``).

**After its Undo** the original's bytes are back (proven by SHA-256), so the record gets back what
the journal kept of it before the trim: its own fingerprint row, research run and Review state. What
a person decided about the trimmed song since stays: an approval given after the trim, and one that
was taken back.

Each change can run twice: a program that ends between it and the journal's last event leaves it to
the next start, which finds the approval already on the new file.

**Audio from a better copy** is the same recording, so all its research moves to the new fingerprint
(:func:`follow_audio`), and after the Undo back to the original's, with what was decided since. Only
without a new fingerprint is it as after a trim: no link, and Undo puts back what was there.

**A file that had changed since its scan** is not the one the record stands for. The repaired file
is read as a new one, and after the Undo the record is exactly as it was, still for the older file
(:func:`put_back_outdated`). So nothing that was given for other bytes ever reaches this file.

**An update that comes late**, because the Library was locked, can find that a scan read the changed
file as a new one. The record is first put back to what it was right before the change
(:func:`as_it_was`), and then follows the file as it would have then.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.compressed_text import compression_enabled
from beatneat.db.identification_carry import SETTLED_IDENTIFICATION_STATES
from beatneat.db.identification_repository import (
    IdentificationWorkRepository,
    _reset_identification_projection,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import FingerprintModel, IdentificationRunModel, InventoryRecordModel
from beatneat.db.proposal_continuity import select_again
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS, FingerprintState, ReviewState

_IDENTIFICATION: Final = (
    "provider_lookup_state",
    "identification_state",
    "confidence_score",
    "recording_confidence_band",
    "release_confidence_score",
    "release_confidence_band",
    "review_state",
    "unresolved_reason",
    "candidate_count",
    "identified_at",
)
_FINGERPRINT: Final = (
    "fingerprint_state",
    "fingerprint_duration_seconds",
    "fingerprinted_at",
    "fingerprint_engine_version",
    "fingerprint_failure_kind",
    "fingerprint_decoded_share",
)
_DATES: Final = frozenset({"fingerprinted_at", "identified_at"})


def before_trim(session_factory: sessionmaker[Session], path: Path) -> dict[str, Any] | None:
    """What the journal keeps of the record at ``path`` before the change (None: no record)."""

    with session_factory() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if model is None:
            return None
        link = model.current_fingerprint_id
        linked = None if link is None else session.get(FingerprintModel, link)
        values = {name: getattr(model, name) for name in (*_IDENTIFICATION, *_FINGERPRINT)}
        return {
            "size_bytes": int(model.size_bytes),
            "modified_time_ns": int(model.modified_time_ns),
            "fingerprint_id": link,
            # A row that is deleted later can give its number to another fingerprint.
            "fingerprint_digest": None if linked is None else linked.fingerprint_digest,
            "identification_run_id": model.current_identification_run_id,
            "values": {
                name: value.isoformat() if isinstance(value, datetime) else value
                for name, value in values.items()
            },
        }


def approval_would_go(session_factory: sessionmaker[Session], path: Path) -> bool:
    """Whether the song at ``path`` has an approval that a trim cannot keep: it was given for an
    earlier version of the file."""

    with session_factory() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if model is None or model.review_state != ReviewState.APPROVED.value:
            return False
        found = path.stat()
        return _current_run(session, model, {(found.st_size, found.st_mtime_ns)}) is None


def _current_run(
    session: Session, model: InventoryRecordModel, snapshots: set[tuple[int, int]]
) -> IdentificationRunModel | None:
    """The record's current research when it stands on its fingerprint and on one of these files
    (size and time)."""

    identifier = model.current_identification_run_id
    run = None if not identifier else session.get(IdentificationRunModel, identifier)
    if (
        run is None
        or run.fingerprint_id != model.current_fingerprint_id
        or (run.source_size_bytes, run.source_modified_time_ns) not in snapshots
    ):
        return None
    return run


def follow_audio(
    session: Session, record_id: int, fingerprint: str | None, seconds: float | None
) -> bool:
    """Link a repaired file's new fingerprint when it differs from the linked one; the research
    of this very file moves with it. Whether the link changed."""

    model = session.get(InventoryRecordModel, record_id)
    link = None if model is None else model.current_fingerprint_id
    linked = None if link is None else session.get(FingerprintModel, link)
    if (
        model is None
        or linked is None
        or linked.algorithm != "chromaprint"  # a reviewer's own values stand on no audio
        or not fingerprint
        or not seconds
        or linked.fingerprint_payload == fingerprint
    ):
        return False
    kept = {
        name: getattr(model, name) for name in ("current_identification_run_id", *_IDENTIFICATION)
    }
    new = IdentificationWorkRepository(session).attach_fingerprint(
        inventory_record_id=record_id,
        fingerprint_payload=fingerprint,
        duration_seconds=seconds,
        generated_at=datetime.now(UTC),
    )
    for name, value in kept.items():
        setattr(model, name, value)
    session.execute(
        update(IdentificationRunModel)
        .where(
            IdentificationRunModel.inventory_record_id == record_id,
            IdentificationRunModel.fingerprint_id == linked.id,
            IdentificationRunModel.source_size_bytes == model.size_bytes,
            IdentificationRunModel.source_modified_time_ns == model.modified_time_ns,
        )
        .values(fingerprint_id=new.id)
    )
    session.flush()
    return True


def put_back_outdated(
    session_factory: sessionmaker[Session], path: Path, before: Mapping[str, Any]
) -> bool:
    """After an Undo: the record at ``path`` as it was ``before`` the repair, for a file that had
    changed since its scan. False, and no change, when that is not possible or a person approved
    the repaired song since."""

    known = TrimmedAudio(before, undone=True)
    with session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        linked = known.original_link(session)
        if (
            model is None
            or model.review_state == ReviewState.APPROVED.value
            or (linked is None and before.get("fingerprint_id") is not None)
        ):
            return False
        approved = known._value("review_state") == ReviewState.APPROVED.value
        if approved and not select_again(session, model, known._run_before()):
            return False
        known.set_outdated(session, model, linked)
    return True


def as_it_was(
    session_factory: sessionmaker[Session], path: Path, before: Mapping[str, Any]
) -> bool:
    """Undo what a scan made of the record at ``path`` after its file was changed: the record is as
    it was ``before`` the change. False, and no change, when the record still stands for that file,
    has followed the change already, or got a newer decision or newer research."""

    known = TrimmedAudio(before, undone=True)
    approved = known._value("review_state") == ReviewState.APPROVED.value
    with session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        linked = known.original_link(session)
        if (
            model is None
            or (linked is None and before.get("fingerprint_id") is not None)
            or (model.size_bytes, model.modified_time_ns)
            == (before["size_bytes"], before["modified_time_ns"])
        ):
            return False
        run = model.current_identification_run_id
        waiting = model.review_state in {ReviewState.NOT_READY.value, ReviewState.REQUIRED.value}
        same = run is not None and run == known._run_before()
        # A scan keeps the proposal without its fingerprint, and asks for a check.
        scanned = (
            model.current_fingerprint_id is None
            and model.unresolved_reason in RECORDING_CHECK_REASONS
        )
        if not waiting or (run is not None and (not scanned if same else not approved)):
            return False
        if same and approved and not select_again(session, model):
            return False
        known.set_outdated(session, model, linked)
    return True


@dataclass(frozen=True, slots=True)
class TrimmedAudio:
    """How one trim, or its Undo (``undone``), changes the record of its song; for
    ``same_recording``, audio from a better copy."""

    before: Mapping[str, Any]
    undone: bool = False
    same_recording: bool = False

    def follows(self, fingerprint: str | None) -> bool:
        """Whether the new fingerprint only takes the old one's place (:func:`follow_audio`)."""

        return self.same_recording and not self.undone and fingerprint is not None

    def needs_fingerprint(self, session_factory: sessionmaker[Session]) -> bool:
        """Whether the file must be fingerprinted: not when the original's own row is there."""

        if not self.undone:
            return True
        with session_factory() as session:
            return self.original_link(session) is None

    def project(
        self,
        session: Session,
        *,
        record_id: int,
        previous: tuple[int, int],
        fingerprint: str | None,
        fingerprint_seconds: float | None,
    ) -> dict[str, Any]:
        """Link the record to the audio its file has now. The record already has the file's size
        and time; ``previous`` is the file's before this change."""

        model = session.get(InventoryRecordModel, record_id)
        if model is None:  # pragma: no cover - the caller just read it
            raise LookupError(f"Inventory record {record_id} does not exist.")
        linked = self.original_link(session) if self.undone else None
        if self.same_recording and self._research_stays(session, model, linked, previous):
            return {"fingerprint_link": "original" if self.undone else "kept"}
        decided = self._decided_run(session, model, previous)
        if linked is not None and decided is None:
            self._put_back(session, model, linked)
            return {"fingerprint_link": "original", "identification": "put back"}
        decision = {name: getattr(model, name) for name in _IDENTIFICATION}
        _reset_identification_projection(model)
        model.current_fingerprint_id = None
        model.fingerprint = None
        model.fingerprint_duration_seconds = None
        model.fingerprint_state = FingerprintState.NOT_STARTED.value
        model.fingerprinted_at = None
        model.fingerprint_engine_version = None
        model.fingerprint_failure_kind = None
        model.fingerprint_decoded_share = None
        session.flush()
        link: int | None = None
        if linked is not None:
            self._link(model, linked)
            link = linked.id
        elif fingerprint is not None and fingerprint_seconds is not None:
            link = (
                IdentificationWorkRepository(session)
                .attach_fingerprint(
                    inventory_record_id=record_id,
                    fingerprint_payload=fingerprint,
                    duration_seconds=fingerprint_seconds,
                    generated_at=datetime.now(UTC),
                )
                .id
            )
        found = "none" if link is None else "new" if linked is None else "original"
        if decided is not None:
            if link is None:
                link = self._no_fingerprint(session, model)
            self._move(decided, model, link)
            for name, value in decision.items():
                setattr(model, name, value)
            model.current_identification_run_id = decided.id
            approved = model.review_state == ReviewState.APPROVED.value
            identification = "approval kept" if approved else "kept"
        else:
            identification = self._carry(model)
        session.flush()
        return {"fingerprint_link": found, "identification": identification}

    def _research_stays(
        self,
        session: Session,
        model: InventoryRecordModel,
        original: FingerprintModel | None,
        previous: tuple[int, int],
    ) -> bool:
        """For the same recording: keep the record's research, which moves to the file that is
        there now. False when its fingerprint is gone or goes: then it is as after a trim."""

        link = model.current_fingerprint_id
        now = None if link is None else session.get(FingerprintModel, link)
        if now is None:
            return False
        if not self.undone:
            if now.algorithm == "chromaprint":
                return False  # the old audio's fingerprint, and there is no new one
        elif original is None:
            return False
        elif (
            now.id != original.id
            and now.algorithm != "manual"
            and (now.algorithm, original.algorithm) != ("chromaprint", "chromaprint")
        ):
            return False  # one of them is a failed fingerprint: no research moves between them
        IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
            inventory_record_id=model.id,
            previous_size_bytes=previous[0],
            previous_modified_time_ns=previous[1],
            size_bytes=model.size_bytes,
            modified_time_ns=model.modified_time_ns,
        )
        if original is not None:
            follow_audio(
                session, model.id, original.fingerprint_payload, original.duration_ms / 1000
            )
            if model.current_fingerprint_id == original.id:
                self._link(model, original)
        session.flush()
        return True

    def original_link(self, session: Session) -> FingerprintModel | None:
        identifier = self.before.get("fingerprint_id")
        row = None if identifier is None else session.get(FingerprintModel, int(identifier))
        if row is None or row.fingerprint_digest != self.before.get("fingerprint_digest"):
            return None
        return row

    def _decided_run(
        self, session: Session, model: InventoryRecordModel, previous: tuple[int, int]
    ) -> IdentificationRunModel | None:
        """The research a person decided on, for the file as it was or (the second time) as it is.
        An Undo also keeps what a person did since with the approval the trim had kept."""

        run = _current_run(session, model, {previous, (model.size_bytes, model.modified_time_ns)})
        if run is None or model.review_state == ReviewState.APPROVED.value:
            return run
        kept = self._value("review_state") == ReviewState.APPROVED.value
        return run if self.undone and kept and run.id == self._run_before() else None

    def _run_before(self) -> str | None:
        identifier = self.before.get("identification_run_id")
        return None if not identifier else str(identifier)

    @staticmethod
    def _no_fingerprint(session: Session, model: InventoryRecordModel) -> int:
        """What an approval stands on when the new file could not be fingerprinted."""

        from beatneat.application.fingerprint_service import FINGERPRINT_ENGINE_VERSION

        row = IdentificationWorkRepository(session).unavailable_fingerprint_row(
            inventory_record_id=model.id,
            size_bytes=model.size_bytes,
            modified_time_ns=model.modified_time_ns,
            duration_seconds=max(model.duration_seconds or 0.0, 0.001),
            reason="The song was changed and fpcalc failed, so it has no fingerprint.",
            generated_at=datetime.now(UTC),
        )
        model.current_fingerprint_id = row
        model.fingerprint_state = FingerprintState.FAILED.value
        model.fingerprint_engine_version = FINGERPRINT_ENGINE_VERSION
        return row

    def set_outdated(
        self, session: Session, model: InventoryRecordModel, linked: FingerprintModel | None
    ) -> None:
        """The record as it was, with its size and time: it still stands for an older file."""

        identifier = self._run_before()
        run = None if identifier is None else session.get(IdentificationRunModel, identifier)
        own = run is not None and run.inventory_record_id == model.id
        model.size_bytes = int(self.before["size_bytes"])
        model.modified_time_ns = int(self.before["modified_time_ns"])
        self._set(model, _IDENTIFICATION)
        if linked is None:
            self._set(model, _FINGERPRINT)
            model.current_fingerprint_id = None
            model.fingerprint = None
        else:
            self._link(model, linked)
        model.current_identification_run_id = identifier if own else None

    def _put_back(
        self, session: Session, model: InventoryRecordModel, linked: FingerprintModel
    ) -> None:
        self._set(model, _IDENTIFICATION)
        self._link(model, linked)
        identifier = self._run_before()
        run = None if identifier is None else session.get(IdentificationRunModel, identifier)
        if run is None or run.inventory_record_id != model.id:
            _reset_identification_projection(model)
            self._carry(model)
        else:
            self._move(run, model, linked.id)
            model.current_identification_run_id = run.id
        session.flush()

    def _link(self, model: InventoryRecordModel, original: FingerprintModel) -> None:
        """The original's own fingerprint, as the record had it."""

        self._set(model, _FINGERPRINT)
        model.current_fingerprint_id = original.id
        ready = self._value("fingerprint_state") == FingerprintState.READY.value
        shared = ready and compression_enabled()
        model.fingerprint_stored = original.fingerprint_payload if ready and not shared else None
        model.fingerprint_shared = shared

    @staticmethod
    def _move(run: IdentificationRunModel, model: InventoryRecordModel, link: int) -> None:
        run.source_size_bytes = model.size_bytes
        run.source_modified_time_ns = model.modified_time_ns
        run.fingerprint_id = link

    def _carry(self, model: InventoryRecordModel) -> str:
        if self._value("identification_state") not in SETTLED_IDENTIFICATION_STATES:
            return "not identified"
        self._set(model, ("identification_state", "identified_at"))
        return "carried"

    def _value(self, name: str) -> Any:
        values = self.before.get("values")
        value = values.get(name) if isinstance(values, Mapping) else None
        return datetime.fromisoformat(value) if name in _DATES and value else value

    def _set(self, model: InventoryRecordModel, names: tuple[str, ...]) -> None:
        for name in names:
            setattr(model, name, self._value(name))


__all__ = [
    "TrimmedAudio",
    "approval_would_go",
    "as_it_was",
    "before_trim",
    "follow_audio",
    "put_back_outdated",
]
