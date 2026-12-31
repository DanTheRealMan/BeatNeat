"""Repair an approved damaged file first, then apply its tags (0.8.61, part repair-on-apply).

For approved tracks with damaged audio, attempt a repair by default or skip the write.
Until 0.8.61 Review's Apply had no integrity gate of its
own: approvals of several rows left damaged sources out, but an approved file was written around
its damage when its format writer accepted it (a cut-short last MP3 frame stayed, a wrong
duration header stayed), and refused when the writer did not (a FLAC whose first frame header is
invalid).

The setting ``approved_damage_handling`` (Settings > Backups and recovery > Writes > When an
approved file is damaged) now decides, for every way Review writes (one track, Bulk Apply and the
Apply bar's batch, Album mode, the automation server and the HTTP API, MCP and command line):

* ``repair_first`` (default): when the app's lossless repairs can fix every fail finding of the
  stored integrity audit, the Apply preview lists each repair as its own step before the tag
  changes (:class:`RepairStep`) and its confirmation covers both (:func:`confirmation`). Apply then
  runs each repair through its existing transaction (:func:`run_repairs`: the final-frame trim
  with its verified backup and trimmed-bytes receipt, the duration header and FLAC repairs with
  the original moved to managed recovery and their journal), audits the repaired file again and
  writes the tags only when the audit passes. A repair that fails, or an audit that still finds
  damage, puts back every repair of that file (:func:`undo_done`) and skips the file with the
  reason. Damage no repair fixes is skipped with its reason.
* ``skip``: every file whose audit found damage is skipped with its reason.

The repairs and what they fix (the Tools windows call them final frames, duration header and FLAC
repair): ``truncated_final_frame`` (the trim), ``duration_header_wrong`` (the header rewrite) and
``flac_structure_invalid`` / ``flac_truncated`` (the FLAC repair, here only when no sample is
lost). Attention findings never count, and neither do the findings that only say the audit could
not judge the bytes (``domain/source_damage``).

Only files whose stored audit is ``fail`` with such findings are planned: an undamaged file costs
one batched database read for the whole Apply and no read of its bytes (:func:`stored_damage`).

0.8.63: a stored verdict of damage that today's audit no longer stands behind
(``audit_version_current``: an older audit named a finding the current one judges again) is
judged again from the file before Apply plans it, read-only and in memory. Example: of five
approved files left out as damaged, four were not: an MPEG Layer II stream under an .mp3 name,
audited before the audit told Layer II from missing audio, and three M4A files audited before it
told a stale media-data size from a truncated copy. The Layer II file is then left out by the
writer's rehearsal with the conversion's name; each M4A gets the MP4 container repair
(``mp4_media_size_stale``: no damage, but the MP4 writer refuses the file until the size is
corrected), which changes only the size field and keeps every sample and tag.

0.8.64: when today's audit cannot judge such a file again, its finding is unknown: the file is
left out of the single and the bulk plan as "Check again first", before any repair
(:func:`plan_unknown`). A confirmed plan is also checked against the verdict again before its
first repair (:func:`_require_confirmed_verdict`): the desktop runs the plan its confirmation
showed, and the verdict that authorized a repair can change while that confirmation is held.

0.8.64: a refused file gets back every repair made for it, including one its step recorded before
it stopped with an error (the trim's receipt is committed before its audit runs; a lossless repair
or conversion is journaled once the original is bound to recovery): each step runs under its own
token, by which :func:`run_repairs` finds that record. The refusal's words are read from the file
after the put-back (:func:`_after_put_back`): "Every repair of the file was put back" only when the
original bytes are at its name, else what is there. A write that stopped after its repairs puts
them back the same way (:func:`undo_for_error`), and never reads "Nothing was written" over a
repair that stayed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import select

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    serialize_mutation_manifest,
)
from beatneat.application.truncated_frame_repair import UnrecordedTrimError
from beatneat.application.write_readiness import (
    RECHECK_OPERATION,
    WriteRefusal,
    WriteRefusalReason,
    WriteRefusedError,
)
from beatneat.automation.recovery_transaction import seen
from beatneat.automation.recovery_transaction import words as plain_words
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.apply_damage import (
    CONVERT_FIRST,
    FINDING_REPAIRS,
    LAYER_II_CODE,
    LAYER_II_WORDS,
    LEAVE_OUT,
    PLANNED_REPAIRS,
    REPAIR_FIRST,
    REPAIR_ORDER,
    SETTING_PATH,
    SKIP,
    TOOL_NAMES,
    RepairKind,
    blocking_codes,
    blocking_texts,
    check_again_reason,
    fail_codes,
    fail_texts,
    layer_ii_not_converted_reason,
    lead_words,
    needs_plan,
    plan_codes,
    plan_texts,
    skip_setting_reason,
    unrepairable_reason,
)
from beatneat.domain.audit_currency import OUTDATED_STATE

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.application.playlist_file_updates import PlaylistProblem
    from beatneat.application.recovery_reservation import ApplyReservation
    from beatneat.automation.service import AutomationService

UNDO_OPERATIONS: Final[Mapping[RepairKind, str]] = {
    "final_frames": "audio.repair.undo",
    "duration_header": "audio.lossless_repairs.undo",
    "flac_rebuild": "audio.lossless_repairs.undo",
    "mp4_container": "audio.lossless_repairs.undo",
    "mp2_conversion": "library.mp2_in_mp3.undo",
}
_TAIL_BYTES: Final = 262_144 + 128
_QUERY_BATCH: Final = 500
_IDENTITY_KEYS: Final = frozenset({"path", "size_bytes", "modified_time_ns", "sha256_hex"})
# 0.8.64: the journal states of a repair or conversion whose original was bound to recovery (its
# own Undo puts it back, STAGED included: the Undo resumes it).
_RECORDED: Final = frozenset({"STAGED", "ORIGINAL_RECOVERED", "REPAIRED", "CONVERTED"})


@dataclass(frozen=True, slots=True)
class RepairStep:
    """One repair an Apply runs before it writes the tags: its kind, its words in the preview and
    the facts the confirmation binds (``plan``)."""

    kind: RepairKind
    text: str
    plan: Mapping[str, Any]

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "tool": TOOL_NAMES[self.kind],
            "text": self.text,
            "plan": dict(self.plan),
            "undo_operation": UNDO_OPERATIONS[self.kind],
        }


@dataclass(frozen=True, slots=True)
class DamagePlan:
    """What an Apply does with one approved file whose stored audit found damage: its repair
    steps, or why it is skipped (``skip_reason``)."""

    path: Path
    findings: tuple[str, ...]
    codes: tuple[str, ...]
    steps: tuple[RepairStep, ...] = ()
    skip_reason: str | None = None
    # 0.8.63: a Layer II file left out is no damage: its refusal is a codec mismatch, with the
    # conversion as its next step.
    refusal_reason: WriteRefusalReason = "damaged_source"
    next_step: Mapping[str, Any] | None = None

    @property
    def skipped(self) -> bool:
        return self.skip_reason is not None

    def binding(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "codes": list(self.codes),
            "steps": [{"kind": step.kind, "plan": dict(step.plan)} for step in self.steps],
            "skipped": self.skipped,
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "findings": list(self.findings),
            "steps": [step.document() for step in self.steps],
            "skipped": self.skipped,
            "reason": self.skip_reason,
        }

    def refusal(self) -> WriteRefusal:
        """The structured refusal of a skipped file (``damaged_source``, like every write's;
        0.8.63: ``not_writable_codec_mismatch`` for a Layer II file, with its next step)."""

        if self.refusal_reason != "damaged_source":
            return WriteRefusal(
                reason=self.refusal_reason,
                message=self.skip_reason or "The file cannot be written as it is.",
                next_step=None if self.next_step is None else dict(self.next_step),
            )
        return WriteRefusal(
            reason="damaged_source",
            message=self.skip_reason or "The file is damaged.",
            damage_codes=self.codes,
        )

    def refused_document(self) -> dict[str, Any]:
        """The file as a Bulk Apply's ``refused`` row (left out, the rest written)."""

        return {**self.refusal().document(self.path), "repairs": self.document()}


@dataclass(frozen=True, slots=True)
class DoneRepair:
    """One repair an Apply ran: what Activity's Undo takes (its own operation and arguments)."""

    path: Path
    kind: RepairKind
    operation_id: str
    text: str
    before_sha256: str
    after_sha256: str

    @property
    def undo_operation(self) -> str:
        return UNDO_OPERATIONS[self.kind]

    @property
    def undo_arguments(self) -> dict[str, Any]:
        if self.kind == "final_frames":
            return {"operation_id": self.operation_id}
        if self.kind == "mp2_conversion":
            return {"conversion_ids": [self.operation_id]}
        return {"repair_ids": [self.operation_id]}

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "tool": TOOL_NAMES[self.kind],
            "text": self.text,
            "operation_id": self.operation_id,
            "before_sha256": self.before_sha256,
            "after_sha256": self.after_sha256,
            "undo": {"operation": self.undo_operation, "arguments": self.undo_arguments},
        }


@dataclass(slots=True)
class RepairBatch:
    """The repairs of one Apply: per file the repairs done, the files skipped with their reason,
    and whether a Pause or Cancel ended the batch before every file was repaired (0.8.61: the
    files repaired before it stay repaired, each with its Undo; ``interrupted`` names the file
    whose repair was under way, which was put back, and ``put_back_problems`` what could not
    be)."""

    done: dict[str, tuple[DoneRepair, ...]] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    stopped: bool = False
    interrupted: str | None = None
    # 0.8.64: each skipped file's refusal reason (``integrity_outdated``: check it again first).
    reasons: dict[str, WriteRefusalReason] = field(default_factory=dict)
    put_back_problems: tuple[str, ...] = ()
    # 0.8.64 (T1010b): the skipped files whose put-back did not leave them as they were (their
    # message says what is there): no batch then says every repair was put back. 0.8.64: each
    # with its name, what is there and its repairs still open, so every way the batch ends says
    # them.
    unrestored: dict[str, LeftChanged] = field(default_factory=dict)

    def all_done(self) -> tuple[DoneRepair, ...]:
        return tuple(repair for repairs in self.done.values() for repair in repairs)

    def unrestored_notes(self) -> tuple[str, ...]:
        """0.8.64: each skipped file not back as it was, in words (its name, then what is there
        and how to undo it)."""

        return tuple(left.note() for left in self.unrestored.values())

    def ended_words(self) -> str:
        """0.8.64: what a Pause or Cancel of the batch left, in words: the files repaired so far
        and each file not back as it was (the one whose repair was under way included, said
        once, in its own words)."""

        problems = () if self.interrupted in self.unrestored else self.put_back_problems
        return kept_words(self.all_done(), problems, self.unrestored_notes())


@dataclass(frozen=True, slots=True)
class LeftChanged:
    """0.8.64: a file left out of a batch whose put-back did not leave it as it was: its path,
    its refusal's words (what is at its name, and how to undo it) and its repairs still open in
    Activity."""

    path: Path
    message: str
    repairs: tuple[DoneRepair, ...] = ()
    # The file's bytes are back as they were; only recording an Undo failed (no media change).
    back: bool = False

    def note(self) -> str:
        return f"{self.path.name}: {self.message}"

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "message": self.message,
            "repairs": [repair.document() for repair in self.repairs],
        }


class RepairRefused(Exception):
    """A repair, or the audit after it, refused the file; its repairs were put back (0.8.64:
    ``restored`` False when the file is not back as it was; the message says what is there)."""

    def __init__(
        self,
        message: str,
        *,
        undo_problems: Sequence[str] = (),
        paths: Sequence[Path] = (),
        refusal_reason: WriteRefusalReason = "damaged_source",
        restored: bool = True,
        still_open: Sequence[DoneRepair] = (),
        untouched_changed: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        # 0.8.64: refused before any repair, and the file at its name is not the confirmed one
        # (another program replaced, moved or locked it): the desktop's headline then says
        # BeatNeat didn't change it, never that it "was left as it is".
        self.untouched_changed = untouched_changed
        # 0.8.64: the repairs whose put-back did not finish (each with its Undo in Activity).
        self.still_open = tuple(still_open)
        # 0.8.64: the structured refusal's reason. Not ``reason``: that is the plain clause
        # ``apply_failure_text.failure_reason`` shows.
        self.refusal_reason: WriteRefusalReason = refusal_reason
        self.undo_problems = tuple(undo_problems)
        # 0.8.63: the confirmed files the refusal is about (Show in Review selects them).
        self.paths = tuple(paths)
        self.restored = restored


class RepairInterrupted(Exception):
    """0.8.61: a Cancel came between two repairs of one file; that file's repairs were put back
    (``undo_problems``: what could not be). 0.8.64: ``left``, the file when it is not back as
    it was or an Undo could not be recorded (what is there, read from it, and its open repairs)."""

    def __init__(
        self, undo_problems: Sequence[str] = (), *, left: LeftChanged | None = None
    ) -> None:
        super().__init__("The file's repair was put back.")
        self.undo_problems = tuple(undo_problems)
        self.left = left


# -- planning (read-only) ------------------------------------------------------------------------


def stored_damage(
    session_factory: sessionmaker[Session], paths: Iterable[Path]
) -> dict[str, tuple[str | None, str | None]]:
    """The ``(state, findings)`` of each path whose audit names damage (or, 0.8.63, a finding the
    writer refuses until a repair), by normalized path: one batched read, no file read. An
    undamaged path is not in the result.

    0.8.63: a stored verdict today's audit no longer stands behind (``audit_version_current``)
    is judged again from the file, read-only and in memory (:func:`_judged_again`), and that
    verdict counts; only such files are read. 0.8.64: one that could not be judged again has the
    state ``outdated`` (unknown), never the older audit's failure."""

    from beatneat.application.audio_integrity import audit_version_current

    keys = sorted({normalize_path(Path(path)) for path in paths})
    found: dict[str, tuple[str | None, str | None]] = {}
    stale: list[tuple[str, str]] = []
    with session_factory() as session:
        for start in range(0, len(keys), _QUERY_BATCH):
            batch = keys[start : start + _QUERY_BATCH]
            rows = session.execute(
                select(
                    InventoryRecordModel.normalized_path,
                    InventoryRecordModel.path,
                    InventoryRecordModel.audio_integrity_state,
                    InventoryRecordModel.audio_integrity_findings,
                    InventoryRecordModel.audio_integrity_version,
                    InventoryRecordModel.header_duration_seconds,
                    InventoryRecordModel.duration_seconds,
                    InventoryRecordModel.fingerprint_duration_seconds,
                    InventoryRecordModel.fingerprint_failure_kind,
                ).where(
                    InventoryRecordModel.normalized_path.in_(batch),
                    InventoryRecordModel.audio_integrity_state.in_(("fail", "attention")),
                )
            )
            for row in rows:
                key, path, state, findings = row[0], row[1], row[2], row[3]
                if not needs_plan(state, findings):
                    continue
                found[str(key)] = (state, findings)
                if not audit_version_current(
                    row[4],
                    row[5],
                    duration_seconds=row[6],
                    decoded_seconds=row[7],
                    findings=findings,
                    fingerprint_failure_kind=row[8],
                ):
                    stale.append((str(key), str(path)))
    for key, path in stale:
        judged = _judged_again(session_factory, Path(path))
        if judged is None:
            found[key] = (OUTDATED_STATE, found[key][1])
        elif needs_plan(*judged):
            found[key] = judged
        else:
            del found[key]
    return found


def _judged_again(
    session_factory: sessionmaker[Session], path: Path
) -> tuple[str | None, str | None] | None:
    """0.8.63: today's audit of one file whose stored verdict is from an older audit, read-only
    and in memory (nothing is saved: an Apply preview changes nothing). None when the audit
    could not judge the bytes (the file changed, or its storage did not answer): the verdict is
    then unknown (0.8.64; before, the stored verdict stood)."""

    from beatneat.application.audio_integrity import judge_in_memory
    from beatneat.db.repositories import InventoryRepository

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    if record is None:
        return None
    # 0.8.63: the shared read-only judgement (application/audio_integrity.judge_in_memory).
    return judge_in_memory(record)


def plan_paths(service: AutomationService, paths: Sequence[Path]) -> dict[str, DamagePlan]:
    """Each damaged path's plan, by normalized path (undamaged paths are left out).

    0.8.63: under When an approved file is MPEG Layer II under .mp3 = Convert it first, each
    .mp3 path that is not damaged is read (its first MPEG frame headers) and a Layer II file
    gets its conversion plan (:func:`plan_conversion`). Under the default nothing more is read:
    such a file is left out by the write's rehearsal, which names the conversion."""

    damaged = stored_damage(service.session_factory, paths)
    settings = service._settings()
    convert = layer_ii_mode(settings) == CONVERT_FIRST
    if not damaged and not convert:
        return {}
    plans: dict[str, DamagePlan] = {}
    for path in paths:
        key = normalize_path(Path(path))
        if key in plans:
            continue
        if key in damaged:
            state, findings = damaged[key]
            plans[key] = (
                plan_unknown(Path(path), findings)
                if state == OUTDATED_STATE
                else plan_damage(service, Path(path), findings, mode=settings_mode(settings))
            )
        elif convert and is_layer_ii_under_mp3(Path(path)):
            plans[key] = plan_conversion(service, Path(path))
    return plans


def settings_mode(settings: Any) -> str:
    return str(getattr(settings, "approved_damage_handling", REPAIR_FIRST))


def layer_ii_mode(settings: Any) -> str:
    """0.8.63: When an approved file is MPEG Layer II under .mp3
    (``approved_layer_ii_handling``)."""

    return str(getattr(settings, "approved_layer_ii_handling", LEAVE_OUT))


def is_layer_ii_under_mp3(path: Path) -> bool:
    """Whether ``path`` is named .mp3 and its first MPEG frames are Layer II (a bounded read of
    the frame headers after the ID3 tag; False when it cannot be read)."""

    from beatneat.audio import mp2_conversion

    if path.suffix.casefold() != ".mp3":
        return False
    try:
        facts = mp2_conversion.mpeg_stream_facts(path)
    except (OSError, ValueError):
        return False
    return facts is not None and facts.layer == 2


def plan_conversion(service: AutomationService, path: Path) -> DamagePlan:
    """0.8.63: a Layer II file's plan under Convert it first: one step, the lossy conversion
    (``mp2_conversion``) with the source and target bitrates, or why it is left out (the MPEG
    Layer II setting's other choice, no MP3 encoder, no backup folder, or the conversion
    preview's refusal), as a codec mismatch with the conversion as its next step. Read-only."""

    next_step = {"operation": "library.mp2_in_mp3.preview", "arguments": {"paths": [str(path)]}}
    base = DamagePlan(
        path=path,
        findings=(LAYER_II_WORDS,),
        codes=(LAYER_II_CODE,),
        refusal_reason="not_writable_codec_mismatch",
        next_step=next_step,
    )
    item = service._mp2_in_mp3().apply_item(path)
    unavailable = item.get("unavailable")
    if unavailable is not None:
        return DamagePlan(
            path=path,
            findings=base.findings,
            codes=base.codes,
            skip_reason=layer_ii_not_converted_reason(
                str(unavailable), str(item.get("error") or "") or None
            ),
            refusal_reason=base.refusal_reason,
            next_step=next_step,
        )
    stream = item.get("stream") or {}
    layer3 = item.get("layer3") or {}
    source_kbps = stream.get("bitrate_kbps")
    target = (
        f"{layer3.get('bitrate_kbps')} kbps CBR"
        if layer3.get("mode") == "cbr"
        else f"VBR {layer3.get('quality') or ''}".strip()
    )
    step = RepairStep(
        "mp2_conversion",
        f"Convert first (lossy): MPEG Layer II {source_kbps} kbps to MP3 {target}; the tags and "
        "cover are copied, and the original goes to managed recovery",
        {
            "source_kbps": source_kbps,
            "target": layer3.get("arguments"),
            "target_mode": layer3.get("mode"),
            "target_kbps": layer3.get("bitrate_kbps"),
        },
    )
    return DamagePlan(
        path=path,
        findings=base.findings,
        codes=base.codes,
        steps=(step,),
        refusal_reason=base.refusal_reason,
        next_step=next_step,
    )


def plan_unknown(path: Path, findings_document: object) -> DamagePlan:
    """0.8.64: the plan of a file whose finding is from an older audit version and could not be
    checked again: left out as "Check again first" (its refusal ``integrity_outdated``, with the
    check as its next step), with no repair step, whatever the finding and the setting."""

    return DamagePlan(
        path=path,
        findings=plan_texts(findings_document),
        codes=plan_codes(findings_document),
        skip_reason=check_again_reason(),
        refusal_reason="integrity_outdated",
        next_step=_recheck_step(path),
    )


def _recheck_step(path: Path) -> dict[str, Any]:
    return {"operation": RECHECK_OPERATION, "arguments": {"paths": [str(path)]}}


def plan_damage(
    service: AutomationService, path: Path, findings_document: object, *, mode: str
) -> DamagePlan:
    """One damaged file's plan (reads the file only to plan its repairs)."""

    codes = plan_codes(findings_document)
    texts = plan_texts(findings_document)
    # "Damaged: ..." for damage; 0.8.63: a write-blocking finding alone is not called damage.
    damage = lead_words(findings_document)
    base = DamagePlan(path=path, findings=texts, codes=codes)
    if mode == SKIP:
        return _skipped(base, skip_setting_reason(findings_document))
    if any(code not in FINDING_REPAIRS for code in fail_codes(findings_document)):
        return _skipped(base, unrepairable_reason(findings_document))
    kinds = tuple(
        kind for kind in REPAIR_ORDER if kind in {PLANNED_REPAIRS[code] for code in codes}
    )
    settings = service._settings()
    if not settings.backup_directory:
        return _skipped(
            base,
            f"{damage} A repair needs a backup folder: choose one in Settings > Backups "
            "and recovery > Backups and Undo > Backup directory, then apply again.",
        )
    ops = service._audio_repairs()
    steps: list[RepairStep] = []
    for kind in kinds:
        step, problem = _plan_step(ops, kind, path, first=not steps)
        if problem is not None:
            return _skipped(base, f"{damage} {problem}")
        if step is not None:
            steps.append(step)
    if not steps:
        return _skipped(
            base,
            f"{damage} The repair found nothing to change in the file as it is now; "
            "check it again (Tools > Audio files > Integrity check), then apply it again.",
        )
    return DamagePlan(path=path, findings=texts, codes=codes, steps=tuple(steps))


def _skipped(base: DamagePlan, reason: str) -> DamagePlan:
    return DamagePlan(path=base.path, findings=base.findings, codes=base.codes, skip_reason=reason)


def _plan_step(
    ops: Any, kind: RepairKind, path: Path, *, first: bool
) -> tuple[RepairStep | None, str | None]:
    """The step of one repair, or why it cannot run (read-only). A step after another one is
    planned on the bytes before both; the execute plans it again on the repaired bytes."""

    if kind == "final_frames":
        from beatneat.application.truncated_frame_repair import locate_truncated_final_frame

        try:
            frame = locate_truncated_final_frame(_read_tail(path))
        except OSError as error:
            return None, f"The file could not be read to plan the repair ({error})."
        if frame is None:
            return None, (
                "Repair final frames found no cut-short last frame it can trim safely; audit "
                "the file again, then apply it again."
            )
        return (
            RepairStep(
                kind,
                f"Repair: trim 1 truncated final frame ({frame.length:,} bytes)",
                {"removed_bytes": frame.length},
            ),
            None,
        )
    backup, ffmpeg = ops._backup(), ops._ffmpeg()
    if ffmpeg is None:
        return None, (
            f"{TOOL_NAMES[kind]} needs ffmpeg (Settings > Audio and formats > Formats and "
            "conversion > ffmpeg), which was not found."
        )
    if kind == "duration_header":
        item = ops._duration_item(path, repair_checksums=False)
        ops._prerequisites(item, backup, ffmpeg)
        if item.get("status") == "not_needed" and not first:
            return None, None
        if item.get("status") != "ready":
            return None, _not_ready(kind, item)
        return (
            RepairStep(
                kind,
                "Repair: rewrite the wrong duration header (every audio frame kept)",
                {"action": item.get("action"), "header": item.get("plan")},
            ),
            None,
        )
    if kind == "mp4_container":
        # 0.8.63: the media-data size alone is corrected; every sample and tag stays.
        item = ops._mp4_container_item(path)
        ops._prerequisites(item, backup, ffmpeg)
        if item.get("status") != "ready":
            return None, _not_ready(kind, item)
        sizes = item.get("plan") or {}
        return (
            RepairStep(
                kind,
                "Repair: correct the MP4 container's media-data size (every audio sample, tag "
                "and cover kept)",
                {
                    "declared_bytes": sizes.get("declared_bytes"),
                    "corrected_bytes": sizes.get("corrected_bytes"),
                },
            ),
            None,
        )
    item = ops._flac_item(path, ffmpeg)
    ops._prerequisites(item, backup, ffmpeg)
    if item.get("status") != "ready":
        return None, _not_ready(kind, item)
    plan = item.get("plan") or {}
    dropped = int(plan.get("dropped_samples") or 0)
    if dropped:
        seconds = plan.get("dropped_seconds")
        return None, (
            f"FLAC repair would keep only the audio that still decodes: {dropped:,} samples "
            f"({seconds} s) are already lost, so it is not run automatically. Run it yourself "
            "from Tools > Audio files > Repair files if that loss is acceptable, then apply again."
        )
    method = str(plan.get("method"))
    if _audio_unproven(plan):
        return None, (
            "FLAC repair would encode this file again, but its audio does not match the checksum "
            "stored in the file (or it has none), so some of the audio may already be damaged. It "
            "is not run automatically. Listen to the file or compare it with a backup, run the "
            "repair yourself from Tools > Audio files > Repair files if it sounds right, then "
            "apply again."
        )
    text = (
        "Repair: fix the FLAC metadata chain (every frame and tag kept)"
        if method == "metadata_block_repair"
        else "Repair: encode the FLAC audio again without losing a sample (tags and pictures kept)"
    )
    facts = item.get("facts") or {}
    decode = facts.get("decode") if isinstance(facts, Mapping) else None
    return (
        RepairStep(
            kind,
            text,
            {
                "method": method,
                "decoded_samples": plan.get("decoded_samples"),
                "decode_sha256": decode.get("sha256") if isinstance(decode, Mapping) else None,
            },
        ),
        None,
    )


def _audio_unproven(plan: Mapping[str, Any]) -> bool:
    """A FLAC to encode again whose audio is not proven by its stored checksum. One damaged byte
    can decode to wrong samples in the right number, and the new file's checksum would hide it."""

    return plan.get("method") == "re_encode" and not plan.get("streaminfo_md5_matches")


def _not_ready(kind: RepairKind, item: Mapping[str, Any]) -> str:
    if item.get("manual_hint"):
        return f"Apply leaves the file as it is. {item['manual_hint']}"
    reason = str(item.get("reason") or item.get("status") or "refused").replace("_", " ")
    return (
        f"{TOOL_NAMES[kind]} cannot fix the file as it is now ({reason}), so Apply leaves it as "
        "it is."
    )


def _read_tail(path: Path) -> bytes:
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - _TAIL_BYTES))
        return handle.read()


def confirmation(base_id: str, plans: Iterable[DamagePlan]) -> str:
    """The confirmation of an Apply whose files have repair steps: the exact write (``base_id``,
    a manifest or a bulk plan) and every repair step bound together. Without repair steps the
    confirmation stays the write's own id, as before 0.8.61."""

    bound = sorted(
        (plan.binding() for plan in plans if plan.steps), key=lambda value: value["path"]
    )
    if not bound:
        return base_id
    payload = json.dumps(
        {"write": base_id, "repairs": bound}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# -- execute -------------------------------------------------------------------------------------


def run_batch(
    service: AutomationService,
    plans: Sequence[DamagePlan],
    *,
    expected: Mapping[str, SourceIdentity],
    is_cancelled: Callable[[], bool] | None = None,
    wait_while_paused: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    reservation: ApplyReservation | None = None,
) -> RepairBatch:
    """Repair each planned file, one at a time. Pause holds at the next file boundary
    (``wait_while_paused``, False when a Cancel ended the wait). Cancel (``is_cancelled``) ends
    the batch at the next boundary; a Cancel that comes between two repairs of one file puts that
    file's repairs back (``interrupted``). A file whose repair is refused is skipped with its
    reason (its repairs put back); the others go on. 0.8.61: when the batch ends early the files
    repaired before it stay repaired (each is its own verified transaction with its Undo) and the
    caller writes no tags."""

    batch = RepairBatch()
    planned = [plan for plan in plans if plan.steps]
    for number, plan in enumerate(planned):
        if wait_while_paused is not None and not wait_while_paused():
            batch.stopped = True
            break
        if is_cancelled is not None and is_cancelled():
            batch.stopped = True
            break
        if progress is not None:
            progress(number, len(planned), plan.path.name)
        key = normalize_path(plan.path)
        try:
            batch.done[key] = (
                run_repairs(service, plan, expected=expected.get(key), is_cancelled=is_cancelled)
                if reservation is None
                else run_repairs(
                    service,
                    plan,
                    expected=expected.get(key),
                    is_cancelled=is_cancelled,
                    reservation=reservation,
                )
            )
        except RepairRefused as refused:
            batch.skipped[key] = refused.message
            batch.reasons[key] = refused.refusal_reason
            if not refused.restored or refused.undo_problems:
                batch.unrestored[key] = LeftChanged(
                    plan.path, refused.message, refused.still_open, back=refused.restored
                )
        except RepairInterrupted as interrupted:
            batch.stopped = True
            batch.interrupted = key
            batch.put_back_problems = interrupted.undo_problems
            if interrupted.left is not None:
                batch.unrestored[key] = interrupted.left
            break
    if progress is not None and not batch.stopped:
        progress(len(planned), len(planned), "repairs done")
    return batch


def run_repairs(
    service: AutomationService,
    plan: DamagePlan,
    *,
    expected: SourceIdentity | None,
    is_cancelled: Callable[[], bool] | None = None,
    reservation: ApplyReservation | None = None,
) -> tuple[DoneRepair, ...]:
    """Run one file's confirmed repairs (:func:`_run_repairs`). 0.8.64: however they end, each
    conversion step of the plan settles its share of the Apply's room once (one that never moved
    its original, refused before or inside its step, gives its share back)."""

    tokens: dict[int, str] = {}
    try:
        return _run_repairs(
            service,
            plan,
            expected=expected,
            is_cancelled=is_cancelled,
            reservation=reservation,
            tokens=tokens,
        )
    finally:
        if reservation is not None:
            _settle_conversion_rooms(service, reservation, plan, tokens, expected)


def _run_repairs(
    service: AutomationService,
    plan: DamagePlan,
    *,
    expected: SourceIdentity | None,
    is_cancelled: Callable[[], bool] | None = None,
    reservation: ApplyReservation | None = None,
    tokens: dict[int, str],
) -> tuple[DoneRepair, ...]:
    """Run one file's confirmed repairs, then audit it again; on any refusal put back every repair
    of the file and raise :class:`RepairRefused` (the file is then exactly as before). 0.8.61: a
    Cancel (``is_cancelled``) between two of its repairs puts back the ones made and raises
    :class:`RepairInterrupted`.

    0.8.64: a step that stopped with an error after its repair was recorded has that repair put
    back too (:func:`_recorded`, found by the step's token); the refusal's words say what is at
    the file's name afterwards, read from the file (:func:`_after_put_back`)."""

    path = plan.path
    if expected is not None:
        try:
            current = capture_source_identity(path)
        except (OSError, ValueError, RuntimeError) as error:
            raise RepairRefused(
                f"The file could not be read before its repair ({error})."
            ) from None
        if current != expected:
            raise RepairRefused(
                "The file changed after the preview, so its repair did not run. Preview again."
            )
    _require_confirmed_verdict(service, plan)
    done: list[DoneRepair] = []
    # 0.8.63: the bytes each step must find: the confirmed source's, then each repair's verified
    # result (a chain: a step never takes its authority from bytes it reads afresh).
    expected_sha256 = None if expected is None else expected.sha256_hex
    original = expected_sha256
    # 0.8.64: the step under way and its token (the trim's receipt id, the journal run of a
    # lossless repair or conversion), by which a repair it recorded before an error is found.
    running: tuple[RepairStep, str] | None = None
    try:
        for index, step in enumerate(plan.steps):
            if index and is_cancelled is not None and is_cancelled():
                raise _interrupted(service, path, original, tuple(done), reservation)
            running = (step, uuid.uuid4().hex)
            tokens[index] = running[1]  # 0.8.64: by which the step's room is settled
            repair = _run_step(
                service,
                step,
                path,
                first=index == 0,
                expected_sha256=expected_sha256,
                reservation=reservation,
                token=running[1],
            )
            running = None
            if repair is not None:
                if expected_sha256 is not None and repair.before_sha256 != expected_sha256:
                    done.append(repair)
                    raise RepairRefused(
                        "The file changed between two of its repairs. Preview again."
                    )
                done.append(repair)
                expected_sha256 = repair.after_sha256 or expected_sha256
        problem = recheck(service, path)
        if problem is not None:
            raise RepairRefused(
                f"The repair ran, but {problem}"
                if problem == UNCHECKED
                else f"The repair ran, but the integrity audit still finds damage: {problem}"
            )
    except RepairInterrupted:
        raise
    except RepairRefused as refused:
        # A step's own refusal settles its transaction: a repair it kept in recovery for its Undo
        # (another file took the name) stays open, and is said; the repairs made before it go back.
        recorded = None if running is None else _recorded(service, running[0], path, running[1])
        problems, still_open = undo_open(service, tuple(done), reservation=reservation)
        words, restored = _after_put_back(path, original, done, problems, kept=recorded is not None)
        raise RepairRefused(
            refused.message + words,
            undo_problems=problems,
            refusal_reason=refused.refusal_reason,
            restored=restored,
            still_open=(*still_open, *(() if recorded is None else (recorded,))),
            untouched_changed=words.startswith(_UNTOUCHED_LEAD),
        ) from None
    except Exception as error:
        if running is not None:
            recorded = _recorded(service, running[0], path, running[1])
            if recorded is not None:
                done.append(recorded)
                if reservation is not None and recorded.kind == "mp2_conversion":
                    # Its put-back parks the converted file in recovery: that room stays.
                    reservation.converted = True
        problems, still_open = undo_open(service, tuple(done), reservation=reservation)
        # An unexpected error may have left anything: the file is read whatever was recorded.
        words, restored = _after_put_back(
            path,
            original,
            done,
            problems,
            read=True,
            unrecorded=error if isinstance(error, UnrecordedTrimError) else None,
        )
        raise RepairRefused(
            f"The repair stopped: {_sentences((plain_words(error),))}" + words,
            undo_problems=problems,
            restored=restored,
            still_open=still_open,
        ) from error
    return tuple(done)


def _interrupted(
    service: AutomationService,
    path: Path,
    original: str | None,
    done: tuple[DoneRepair, ...],
    reservation: ApplyReservation | None,
) -> RepairInterrupted:
    """0.8.64: a Cancel between two repairs of one file: its repairs are put back and the file is
    read afterwards; when it is not back as it was, or an Undo could not be recorded, the
    interruption carries it (what is there and its open repairs), so the batch says it."""

    problems, still_open = undo_open(service, done, reservation=reservation)
    words, back = _after_put_back(path, original, done, problems, read=True)
    if back and not problems:
        return RepairInterrupted(problems)
    return RepairInterrupted(
        problems,
        left=LeftChanged(
            path, "Cancel came while it was being repaired." + words, still_open, back=back
        ),
    )


def _recorded(
    service: AutomationService, step: RepairStep, path: Path, token: str
) -> DoneRepair | None:
    """0.8.64: the repair a step recorded before it stopped with an error, for its put-back: the
    trim's receipt (committed before the trimmed file's audit), or the journal entry of a lossless
    repair or conversion once the original was bound to recovery (the entry's own Undo finishes
    one interrupted there). None when the step recorded none: its own transaction then left the
    file as it was."""

    try:
        if step.kind == "final_frames":
            from beatneat.db.audio_repair_repository import AudioRepairRepository

            with service.session_factory() as session:
                receipt = AudioRepairRepository(session).get(token)
            if receipt is None or receipt.undone_at is not None:
                return None
            operation_id, before, after = token, receipt.before_sha256, receipt.after_sha256
        else:
            ops: Any = (
                service._mp2_in_mp3() if step.kind == "mp2_conversion" else service._audio_repairs()
            )
            entry = next(
                (item for item in ops._journal().run_entries(token) if item.state in _RECORDED),
                None,
            )
            if entry is None:
                return None
            operation_id = entry.entry_id
            before = str(entry.started.get("sha256") or "")
            after = str(entry.outcome.get("sha256") or entry.outcome.get("staged_sha256") or "")
    except Exception:
        return None  # the words then say what the file is (read from it)
    return DoneRepair(
        path=path,
        kind=step.kind,
        operation_id=operation_id,
        text=step.text,
        before_sha256=before,
        after_sha256=after,
    )


def _after_put_back(
    path: Path,
    original: str | None,
    done: Sequence[DoneRepair],
    problems: Sequence[str],
    *,
    read: bool = False,
    kept: bool = False,
    unrecorded: UnrecordedTrimError | None = None,
) -> tuple[str, bool]:
    """0.8.64: what a refused file is after its put-back, in words read from the file (never
    assumed), and whether it is back as it was: "Every repair of the file was put back" only when
    the confirmed bytes (``original``) are at its name; else what is there, with what could not be
    put back. A refusal before any repair changed nothing; ``read``: the file is read anyway (an
    unexpected error may have left anything); ``kept``: a step kept the original in recovery, its
    entry open for Undo. "Undo it from Activity" only while a repair is open there.

    0.8.64 (T1010b): ``unrecorded``, a trim neither recorded nor put back: nothing in Activity can
    undo it, so the words say where its verified original is.

    0.8.64: a refusal before any repair still reads the file when the confirmed bytes are known:
    another program may have changed it meanwhile, and then the words say BeatNeat didn't
    change it and what is at its name, never "The file was not changed". Nothing of
    BeatNeat's is left to put back, so it counts as restored."""

    if not (done or read or kept):
        if original is not None:
            found = _at_name(path, original, ())
            if found != "back":
                return _UNTOUCHED_LEAD + _UNTOUCHED[found] + ".", True
        return " The file was not changed.", True
    original = original or (done[0].before_sha256 if done else "") or None
    repaired = {repair.after_sha256 for repair in done} - {""}
    if unrecorded is not None:
        repaired.add(unrecorded.after_sha256)
    found = _at_name(path, original, repaired)
    back = found == "back"
    if back and not problems and not kept:
        return (
            " Every repair of the file was put back." if done else " The file was not changed."
        ), True
    if back and problems:
        # 0.8.64: the bytes are back; only recording the Undo failed.
        return (
            " The file is back as it was, but its Undo could not be recorded: "
            + _sentences(problems)
            + " Undo it from Activity to record it."
        ), back
    words = " " + _sentence(_AT_NAME[found])
    if problems:
        words += " Putting a repair back failed: " + _sentences(problems)
    if unrecorded is not None and not back:
        words += (
            " The trim could not be recorded, so Activity cannot undo it: "
            + _unrecorded_words(path, unrecorded.backup_path, found)
        )
    return words + (" Undo it from Activity." if problems or kept else ""), back


def _unrecorded_words(path: Path, backup: Path | None, found: str) -> str:
    """0.8.64: how to put back a trim nothing recorded, by what is at its name (``found``, one of
    :data:`_AT_NAME`): never over another file, or one that could not be read."""

    if backup is None:
        return "no copy of its original was kept."
    kept = f"its verified original is kept at {backup}."
    if found == "repaired":
        return f"{kept} Copy it back over the trimmed file at {path} to put the file back."
    if found == "missing":
        return f"{kept} Copy it back to {path} to put the file back."
    return (
        f"{kept} The file now at {path} is another one (or could not be read): keep both. Copy "
        "the original to a free name beside it, then choose which to keep."
    )


# 0.8.64 (T1010b): the recheck's words when no audit could judge the repaired bytes.
UNCHECKED: Final = "the audit could not check the repaired file."

# 0.8.64 (T1010b): what is at a file's name after a put-back, read from the file.
_AT_NAME: Final[Mapping[str, str]] = {
    "back": "the file is back as it was",
    "missing": "no file is at its name",
    "unreadable": "the file could not be read to check it",
    "repaired": "the file at its name is still the repaired one",
    "other": "the file at its name is neither the original nor a repaired copy",
}
# 0.8.64: what is at the name when BeatNeat changed nothing but the file is not the one the
# preview confirmed (another program changed, moved or locked it meanwhile).
_UNTOUCHED_LEAD: Final = " BeatNeat didn't change the file, but "
_UNTOUCHED: Final[Mapping[str, str]] = {
    "missing": "no file is at its name now",
    "unreadable": "the file at its name could not be read to check it",
    "repaired": "the file at its name is no longer the one the preview confirmed",
    "other": "the file at its name is no longer the one the preview confirmed",
}


def _at_name(path: Path, original: str | None, repaired: Iterable[str]) -> str:
    """0.8.64: which of :data:`_AT_NAME` the file at ``path`` is (``original``: the confirmed
    bytes; ``repaired``: the bytes the repairs made)."""

    if not os.path.lexists(path):
        return "missing"
    try:
        current = capture_source_identity(path).sha256_hex
    except Exception:
        return "unreadable"
    if original is not None and current == original:
        return "back"
    return "repaired" if current in set(repaired) else "other"


def _sentence(clause: str) -> str:
    return clause[:1].upper() + clause[1:] + "."


@dataclass(frozen=True, slots=True)
class PutBack:
    """0.8.64 (T1010b): what putting repairs back left, read from the files afterwards: the
    repairs that could not be put back (``problems``) and each file not back as it was
    (``left``: its name and which of :data:`_AT_NAME` it is)."""

    files: int = 0
    problems: tuple[str, ...] = ()
    left: tuple[tuple[str, str], ...] = ()

    @property
    def back(self) -> bool:
        """Every file is back as it was (a repair's Undo may still have failed)."""

        return not self.left

    @property
    def restored(self) -> bool:
        return not self.left and not self.problems

    def words(self) -> str:
        """The outcome in words: "Every repair ... was put back" only when it was."""

        if self.restored:
            return (
                " Every repair of the file was put back."
                if self.files == 1
                else " Every repair was put back."
            )
        if self.files == 1 and self.left:
            words = " " + _sentence(_AT_NAME[self.left[0][1]])
        elif self.left:
            words = (
                " Not back as it was: "
                + "; ".join(f"{name} ({_AT_NAME[key]})" for name, key in self.left)
                + "."
            )
        else:
            # 0.8.64: the bytes are back; only recording an Undo failed.
            return (
                (
                    " The file is back as it was, but its Undo"
                    if self.files == 1
                    else " The files are back, but an Undo"
                )
                + " could not be recorded: "
                + _sentences(self.problems)
                + " Undo it from Activity to record it."
            )
        if self.problems:
            words += (
                " Putting a repair back failed: "
                + _sentences(self.problems)
                + " Undo it from Activity."
            )
        return words


def read_put_back(repairs: Sequence[DoneRepair], problems: Sequence[str]) -> PutBack:
    """0.8.64 (T1010b): read each repaired file after its repairs were put back (``problems``:
    what their Undo could not do): back as it was only when its first repair's original bytes
    are at its name, never assumed from the Undo's result."""

    chains: dict[str, list[DoneRepair]] = {}
    for repair in repairs:
        chains.setdefault(normalize_path(repair.path), []).append(repair)
    left: list[tuple[str, str]] = []
    for chain in chains.values():
        found = _at_name(
            chain[0].path,
            chain[0].before_sha256 or None,
            {repair.after_sha256 for repair in chain} - {""},
        )
        if found != "back":
            left.append((chain[0].path.name, found))
    return PutBack(files=len(chains), problems=tuple(problems), left=tuple(left))


def put_back(
    service: AutomationService,
    repairs: Sequence[DoneRepair],
    *,
    reservation: ApplyReservation | None = None,
) -> PutBack:
    """0.8.64 (T1010b): put ``repairs`` back (:func:`undo_done`) and read the files after."""

    return read_put_back(repairs, undo_done(service, repairs, reservation=reservation))


def _require_confirmed_verdict(service: AutomationService, plan: DamagePlan) -> None:
    """0.8.64 (T1010): a confirmed plan's repairs run only while the verdict that authorized them
    stands. The confirmation binds the file's bytes, not its audit, and the desktop runs the plan
    its confirmation showed: a verdict that became unknown meanwhile (an older audit's finding
    today's audit cannot check again) or names other findings stops the file before any repair.
    A Layer II conversion is planned from the file itself, not from its audit."""

    if all(step.kind == "mp2_conversion" for step in plan.steps):
        return
    found = stored_damage(service.session_factory, [plan.path]).get(normalize_path(plan.path))
    if found is not None and found[0] == OUTDATED_STATE:
        raise RepairRefused(check_again_reason(), refusal_reason="integrity_outdated")
    if found is None or plan_codes(found[1]) != plan.codes:
        raise RepairRefused(
            "The file's integrity audit changed after the preview, so its repair did not run. "
            "Preview again."
        )


def _run_step(
    service: AutomationService,
    step: RepairStep,
    path: Path,
    *,
    first: bool,
    expected_sha256: str | None = None,
    reservation: ApplyReservation | None = None,
    token: str | None = None,
) -> DoneRepair | None:
    """One repair step. 0.8.63 (T1006 finding 2): an Apply that converts first reserved the
    conversion's original with its projected peak (``reservation``, ``automation/
    convert_first_capacity``), so the conversion step reserves nothing more; it marks the
    reservation's conversion begun and done, for what the Apply then keeps counted.

    0.8.64: ``token`` names what the step records (the trim's receipt, the journal run of a
    lossless repair or conversion), so a repair recorded before an error is found and put back."""

    token = token or uuid.uuid4().hex

    settings = service._settings()
    if not settings.backup_directory:
        raise RepairRefused(
            "A repair needs a backup folder (Settings > Backups and recovery > Backups and Undo > "
            "Backup directory)."
        )
    backup = Path(settings.backup_directory).expanduser().resolve(strict=False)
    reserved = reservation is not None and step.kind == "mp2_conversion"
    try:
        size = path.stat().st_size
        if not reserved:
            service._require_recovery_capacity(
                service._recovery_capacity(backup, planned_file_count=1, planned_bytes=size)
            )
    except OSError as error:
        raise RepairRefused(f"The file could not be read before its repair ({error}).") from None
    except ValueError as error:
        raise RepairRefused(str(error)) from None
    if step.kind == "final_frames":
        return _run_trim(
            service, step, path, first=first, expected_sha256=expected_sha256, token=token
        )
    if step.kind == "mp2_conversion":
        # 0.8.64: its share of the room is settled by run_repairs, however the step ends.
        converted = _run_conversion(
            service, step, path, expected_sha256=expected_sha256, token=token
        )
        if reservation is not None:
            reservation.converted = True
        return converted
    return _run_lossless(
        service, step, path, backup, first=first, expected_sha256=expected_sha256, token=token
    )


def _settle_conversion_rooms(
    service: AutomationService,
    reservation: ApplyReservation,
    plan: DamagePlan,
    tokens: Mapping[int, str],
    expected: SourceIdentity | None,
) -> None:
    """0.8.64: once per conversion step of ``plan``: one whose original reached recovery keeps
    its room (the Apply's ``converting``); one that never moved it (refused before its step
    started, by its own checks, or never reached) gives its own share back at once, whatever the
    batch's other conversions did. The share is the confirmed source's size, the one the Apply
    reserved (the file may have changed since)."""

    from beatneat.application.recovery_reservation import CONVERSION

    for index, step in enumerate(plan.steps):
        if step.kind != "mp2_conversion":
            continue
        token = tokens.get(index)
        if token is not None and _conversion_began(service, token):
            reservation.converting = True
            continue
        if expected is not None:
            size = expected.size_bytes
        else:
            try:
                size = plan.path.stat().st_size
            except OSError:
                size = 0
        reservation.release_share(CONVERSION, 1, size)


# The journal events after which a conversion's original is (or was) in recovery.
_ORIGINAL_MOVED: Final = frozenset({"ORIGINAL_RECOVERED", "CONVERTED", "UNDONE", "UNDO_FAILED"})


def _conversion_began(service: AutomationService, token: str) -> bool:
    """0.8.64: whether the conversion run ``token`` moved its original into recovery, read from
    its journal's events, never from its state alone: an event once the original was in
    recovery, a ``FAILED`` that names the recovery copy (the original was copied back out of
    it, so the copy stays), or a proven copy at the recovery path its ``STAGED`` event bound.
    Not readable: True (the room stays, the safe side)."""

    from beatneat.platform_paths import managed_path

    try:
        journal = service._mp2_in_mp3()._journal()
        for entry in journal.run_entries(token):
            for event in journal.events(entry.entry_id):
                details = event.details or {}
                if event.event_type in _ORIGINAL_MOVED:
                    return True
                if event.event_type == "FAILED" and details.get("recovery_path"):
                    return True
                copy = details.get("recovery_path")
                if event.event_type == "STAGED" and copy:
                    copy = managed_path(Path(str(copy)))
                    if copy.parent.is_dir() and seen(copy) == details.get("recovery_sha256"):
                        return True
        return False
    except Exception:
        return True


def _run_conversion(
    service: AutomationService,
    step: RepairStep,
    path: Path,
    *,
    expected_sha256: str | None = None,
    token: str | None = None,
) -> DoneRepair:
    """0.8.63: the confirmed Layer II file converted through ``library.mp2_in_mp3``'s own
    transaction (journal, verification, the original to managed recovery, the file scanned and
    audited again), never renamed; a conversion that cannot be made leaves the file as it was."""

    ops = service._mp2_in_mp3()
    item = ops.apply_item(path)
    unavailable = item.get("unavailable")
    if unavailable is not None:
        raise RepairRefused(
            layer_ii_not_converted_reason(str(unavailable), str(item.get("error") or "") or None)
        )
    layer3 = item.get("layer3") or {}
    if (item.get("stream") or {}).get("bitrate_kbps") != step.plan.get("source_kbps") or (
        layer3.get("arguments") != step.plan.get("target")
    ):
        raise RepairRefused("The conversion differs from the preview. Preview again.")
    result = ops.convert_before_write(path, expected_sha256=expected_sha256, run=token)
    if result.get("state") == "NOT_READY" and result.get("unavailable") == "source_changed":
        raise RepairRefused(
            "The file changed after it was checked, so it was not converted. Preview again."
        )
    _require_settled(step.kind, result)
    if result.get("state") != "CONVERTED":
        raise RepairRefused(
            f"{TOOL_NAMES[step.kind]} could not convert the file; nothing changed: "
            + str(result.get("error") or result.get("code") or result.get("unavailable") or "")
        )
    return DoneRepair(
        path=path,
        kind="mp2_conversion",
        operation_id=str(result["conversion_id"]),
        text=step.text,
        before_sha256=str(result.get("before_sha256") or ""),
        after_sha256=str(result.get("after_sha256") or ""),
    )


def _run_trim(
    service: AutomationService,
    step: RepairStep,
    path: Path,
    *,
    first: bool,
    expected_sha256: str | None = None,
    token: str | None = None,
) -> DoneRepair:
    from beatneat.application.truncated_frame_repair import locate_truncated_final_frame

    frame = locate_truncated_final_frame(_read_tail(path))
    if frame is None or (first and frame.length != step.plan.get("removed_bytes")):
        raise RepairRefused("The cut-short last frame differs from the preview. Preview again.")
    item, result = service._repair_truncated_frame_with_result(
        path, expected_sha256=expected_sha256, operation_id=token
    )
    if result is None or item.get("outcome") != "repaired":
        raise RepairRefused(
            "Repair final frames could not trim the last frame ("
            + str(item.get("message") or "no partial frame was found")
            + ")."
        )
    return DoneRepair(
        path=path,
        kind="final_frames",
        operation_id=str(item["operation_id"]),
        text=step.text,
        before_sha256=str(result.before_sha256 or ""),
        after_sha256=str(result.after_sha256 or ""),
    )


def _run_lossless(
    service: AutomationService,
    step: RepairStep,
    path: Path,
    backup: Path,
    *,
    first: bool,
    expected_sha256: str | None = None,
    token: str | None = None,
) -> DoneRepair | None:
    ops = service._audio_repairs()
    ffmpeg = ops._ffmpeg()
    if ffmpeg is None:
        raise RepairRefused(f"{TOOL_NAMES[step.kind]} needs ffmpeg, which was not found.")

    def require_expected(item: Mapping[str, Any]) -> None:
        # 0.8.63: the item is read afresh; its bytes must be the confirmed ones (or the previous
        # repair's verified result). The repair's own transaction then checks that these bytes
        # are still there before it stages anything.
        found = item.get("sha256")
        if expected_sha256 is not None and found is not None and found != expected_sha256:
            raise RepairRefused(
                "The file changed after it was checked, so its repair did not run. Preview again."
            )

    if step.kind == "duration_header":
        item = ops._duration_item(path, repair_checksums=False)
        require_expected(item)
        ops._prerequisites(item, backup, ffmpeg)
        if item.get("status") == "not_needed" and not first:
            return None
        if item.get("status") != "ready":
            raise RepairRefused(_not_ready(step.kind, item))
        if first and (
            item.get("action") != step.plan.get("action")
            or item.get("plan") != step.plan.get("header")
        ):
            raise RepairRefused("The duration header differs from the preview. Preview again.")
        stage = ops._stage_duration_header
    elif step.kind == "mp4_container":
        item = ops._mp4_container_item(path)
        require_expected(item)
        ops._prerequisites(item, backup, ffmpeg)
        if item.get("status") != "ready":
            raise RepairRefused(_not_ready(step.kind, item))
        sizes = item.get("plan") or {}
        if first and (
            sizes.get("declared_bytes") != step.plan.get("declared_bytes")
            or sizes.get("corrected_bytes") != step.plan.get("corrected_bytes")
        ):
            raise RepairRefused("The MP4 container differs from the preview. Preview again.")
        stage = ops._stage_mp4_container
    else:
        item = ops._flac_item(path, ffmpeg)
        require_expected(item)
        ops._prerequisites(item, backup, ffmpeg)
        if item.get("status") != "ready":
            raise RepairRefused(_not_ready(step.kind, item))
        plan = item.get("plan") or {}
        decode = (item.get("facts") or {}).get("decode") or {}
        if (
            int(plan.get("dropped_samples") or 0)
            or _audio_unproven(plan)
            or plan.get("method") != step.plan.get("method")
            or decode.get("sha256") != step.plan.get("decode_sha256")
        ):
            raise RepairRefused("The FLAC file differs from the preview. Preview again.")
        stage = ops._stage_flac
    result = ops.repair_one(
        step.kind, item, run=token or uuid.uuid4().hex, backup=backup, stage=stage
    )
    _require_settled(step.kind, result)
    if result.get("state") != "REPAIRED":
        raise RepairRefused(
            f"{TOOL_NAMES[step.kind]} refused the file; nothing changed: "
            + str(result.get("error") or result.get("code") or "the repair failed")
        )
    return DoneRepair(
        path=path,
        kind=step.kind,
        operation_id=str(result["repair_id"]),
        text=step.text,
        before_sha256=str(result.get("before_sha256") or ""),
        after_sha256=str(result.get("after_sha256") or ""),
    )


def _require_settled(kind: RepairKind, result: Mapping[str, Any]) -> None:
    """0.8.63: a repair or conversion that stopped after the original left its place and could not
    put it back (another file took the place, a drive went away): its entry stays open, and the
    error says where the original is. One that is done but could not be recorded goes back, as
    after any other error (:func:`_run_repairs`)."""

    if result.get("code") == "not_journaled":
        raise OSError(str(result.get("error")))
    if result.get("state") in {"STARTED", "STAGED", "ORIGINAL_RECOVERED"}:
        raise RepairRefused(
            f"{TOOL_NAMES[kind]} could not finish, so no tags were written: {result.get('error')}"
        )


def recheck(service: AutomationService, path: Path) -> str | None:
    """The integrity audit of the repaired file: None when it passes (or only needs attention),
    else what it still finds. The repairs audit the file themselves; it is audited again here only
    when that audit is missing or no longer matches the file."""

    from beatneat.application.audio_integrity import AudioIntegrityAuditService
    from beatneat.db.repositories import InventoryRepository

    def current() -> Any:
        with service.session_factory() as session:
            return InventoryRepository(session).get_by_path(path)

    record = current()
    if record is None:
        return "the file is no longer in the Library."
    if not _audit_matches(record):

        class _Never:
            def is_cancelled(self) -> bool:
                return False

        try:
            AudioIntegrityAuditService(service.session_factory).audit([record], _Never())
        except Exception:
            # 0.8.64 (T1010b): an audit that fails is no verdict, never an older one.
            return UNCHECKED
        record = current()
        if record is None or not _audit_matches(record):
            return UNCHECKED
    state = getattr(record, "audio_integrity_state", None)
    findings = getattr(record, "audio_integrity_findings", None)
    if blocking_codes(findings):
        # 0.8.63: the container still needs its repair (the writer would refuse it).
        return " ".join(blocking_texts(findings))
    if state in {"pass", "attention"}:
        return None
    if state == "fail" and not fail_codes(findings):
        return None
    return " ".join(fail_texts(findings)) or f"the audit says {state}."


def _audit_matches(record: Any) -> bool:
    if getattr(record, "audio_integrity_state", None) not in {"pass", "attention", "fail"}:
        return False
    try:
        stat = Path(record.path).stat()
    except OSError:
        return False
    return bool(stat.st_size == record.size_bytes and stat.st_mtime_ns == record.modified_time_ns)


def undo_done(
    service: AutomationService,
    done: Sequence[DoneRepair],
    *,
    reservation: ApplyReservation | None = None,
) -> tuple[str, ...]:
    """Put back repairs, newest first, through each repair's own Undo; the problems, if any.

    0.8.64 (T1010b): the copies a put-back parks in recovery are counted as it makes them
    (:func:`_count_parked`: the Apply's ``reservation``, else a reservation of their own)."""

    return undo_open(service, done, reservation=reservation)[0]


def undo_open(
    service: AutomationService,
    done: Sequence[DoneRepair],
    *,
    reservation: ApplyReservation | None = None,
) -> tuple[tuple[str, ...], tuple[DoneRepair, ...]]:
    """0.8.64: :func:`undo_done`, with the repairs whose Undo did not finish (still open in
    Activity, each with its Undo)."""

    problems: list[str] = []
    still_open: list[DoneRepair] = []
    for repair in reversed(tuple(done)):
        try:
            result = _undo_one(service, repair)
        except Exception as error:
            problems.append(f"{TOOL_NAMES[repair.kind]} of {repair.path.name}: {error}")
            still_open.append(repair)
            continue
        # 0.8.64: a parked copy counts as soon as it exists, even when the Undo could not be
        # recorded afterwards.
        _count_parked(service, result, reservation)
        problem = _undo_problem(repair, result)
        if problem is not None:
            problems.append(f"{TOOL_NAMES[repair.kind]} of {repair.path.name}: {problem}")
            still_open.append(repair)
    return tuple(problems), tuple(reversed(still_open))


# The copies a lossless repair's or a conversion's Undo parks in recovery (the repaired or
# converted file, a leftover staged copy, the file an incomplete rollback left there).
_PARKED_KEYS: Final = (
    "repaired_recovery_path",
    "mp3_recovery_path",
    "staged_recovery_path",
    # 0.8.64: the file an Undo's incomplete rollback left in recovery.
    "rollback_path",
)


def _count_parked(
    service: AutomationService, result: Mapping[str, Any], reservation: ApplyReservation | None
) -> None:
    """0.8.64 (T1010b): the copies a put-back parked in recovery stay counted until the next count
    of the folder, so no later check passes a limit by them: as the Apply's ``PARKED`` part (kept
    whatever becomes of its write), or, outside an Apply's reservation, as a reservation of their
    own. Before, only the room a conversion's put-back was given in advance counted, and a Bulk
    Apply's reassessment gave even that back."""

    from beatneat.application.recovery_capacity import reserve_recovery_space
    from beatneat.application.recovery_reservation import PARKED

    sizes: list[int] = []
    for item in result.get("results", ()):
        for key in _PARKED_KEYS:
            value = item.get(key)
            if isinstance(value, str) and value:
                with contextlib.suppress(OSError):
                    sizes.append(Path(value).stat().st_size)
    directory = service._settings().backup_directory
    if not sizes or not directory:
        return
    root = Path(directory).expanduser().resolve(strict=False)
    if reservation is not None:
        reservation.hold_unchecked(root, PARKED, len(sizes), sum(sizes))
    else:
        reserve_recovery_space(root, len(sizes), sum(sizes))


def _undo_one(service: AutomationService, repair: DoneRepair) -> dict[str, Any]:
    if repair.kind == "final_frames":
        return service.undo_truncated_frame_repair(repair.operation_id)
    if repair.kind == "mp2_conversion":
        # 0.8.63: the conversion's own Undo (the original MP2 bytes back from recovery).
        return dict(service._mp2_in_mp3().undo(conversion_ids=[repair.operation_id]))
    return dict(service._audio_repairs().undo(repair_ids=[repair.operation_id]))


def _undo_problem(repair: DoneRepair, result: Mapping[str, Any]) -> str | None:
    """0.8.64: what a lossless repair's or a conversion's Undo ``result`` left undone (None:
    every entry undone): its error, else the state it ended in."""

    if repair.kind == "final_frames":
        return None
    items = tuple(result.get("results", ()))
    if items and all(_undone(item) for item in items):
        return None
    errors = [str(item["error"]) for item in items if not _undone(item) and item.get("error")]
    if errors:
        return "; ".join(errors)
    states = {str(item.get("state")) for item in items}
    return f"the repair Undo ended {', '.join(sorted(states)) or 'unknown'}"


def _undone(item: Mapping[str, Any]) -> bool:
    """0.8.64: an Undo result that leaves the original at its name: Undone, or an entry its Undo
    resumed and found never moved the original (FAILED: nothing changed)."""

    return item.get("state") == "UNDONE" or (
        item.get("state") == "FAILED" and bool(item.get("resumed"))
    )


# -- binding the write to the repaired bytes -----------------------------------------------------


def manifest_intent(manifest: MutationManifest, repaired: Iterable[Path]) -> dict[str, Any]:
    """A manifest's write without the byte identities of the repaired files (and the ids and
    staged names derived from them): equal for the confirmed write and the one rebuilt on the
    repaired bytes exactly when both write the same values, paths, companions and playlists."""

    masked = {normalize_path(Path(path)) for path in repaired}
    document = json.loads(serialize_mutation_manifest(manifest))
    for key in ("manifest_id", "backup_path", "staging_path"):
        document.pop(key, None)
    return cast(dict[str, Any], _mask(document, masked))


def _mask(value: Any, masked: set[str]) -> Any:
    if isinstance(value, dict):
        if (
            set(value) >= _IDENTITY_KEYS
            and isinstance(value.get("path"), str)
            and normalize_path(Path(value["path"])) in masked
        ):
            return {"path": value["path"]}
        return {key: _mask(item, masked) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask(item, masked) for item in value]
    return value


def require_same_write(
    confirmed: Sequence[MutationManifest],
    rebuilt: Sequence[MutationManifest],
    repairs: Mapping[str, Sequence[DoneRepair]],
    unreachable: Iterable[PlaylistProblem] = (),
) -> tuple[Path, ...]:
    """Refuse when the write rebuilt on the repaired bytes is not the confirmed one, or a repaired
    file is not exactly the bytes its last repair left.

    0.8.63: members are matched by their source path; the refusal names each member whose write
    differs (or is missing) by its path inside the library and carries the confirmed paths, so
    Show in Review selects them. A difference no member explains (the order) keeps a batch-level
    sentence; the first repaired member is never blamed by default.

    0.8.64 (one folder read error must not prevent the other playlists'
    updates): ``unreachable`` is the rebuilt search's playlist problems. A confirmed playlist
    edit the rebuilt write no longer has, inside a library folder the search could not look in
    (a folder problem, never one that asks), is left out, and the rest must still be exactly the
    confirmed write; the playlists left out are returned for the Apply's note
    (:func:`unreached_playlists_words`). Any other difference still refuses.

    Review fix (T1014b): only a playlist the rebuilt search actually could not reach is left
    out, by the search's own evidence (``PlaylistProblem.reached_below``): a playlist inside a
    saved library folder the search went through, with no folder it could not look in between,
    was reached, and its change is compared exactly."""

    from beatneat.application.apply_failure_text import member_name

    repaired = {Path(repair.path) for done in repairs.values() for repair in done}
    confirmed_by = {normalize_path(item.source.path): item for item in confirmed}
    rebuilt_by = {normalize_path(item.source.path): item for item in rebuilt}
    left_out = _out_of_reach(confirmed, rebuilt, unreachable)
    left_keys = {normalize_path(path) for path in left_out}

    def intent(item: MutationManifest) -> dict[str, Any]:
        document = manifest_intent(item, repaired)
        return _without_playlists(document, left_keys) if left_keys else document

    changed = [
        item
        for key, item in confirmed_by.items()
        if key not in rebuilt_by or intent(item) != intent(rebuilt_by[key])
    ] + [item for key, item in rebuilt_by.items() if key not in confirmed_by]
    if changed:
        names = ", ".join(member_name(item) for item in changed[:3]) + (
            f" and {len(changed) - 3:,} more" if len(changed) > 3 else ""
        )
        raise RepairRefused(
            f"The approved change of {names} differs once the batch's damaged files are "
            "repaired, so nothing was written. Preview again.",
            paths=tuple(item.source.path for item in changed),
        )
    if list(confirmed_by) != list(rebuilt_by):
        raise RepairRefused(
            "The batch's order differs once its damaged files are repaired, so nothing was "
            "written. Preview again."
        )
    for key, done in repairs.items():
        if not done:
            continue
        manifest = rebuilt_by.get(key)
        if manifest is None or manifest.source.sha256_hex != done[-1].after_sha256:
            source = confirmed_by.get(key)
            name = member_name(source) if source is not None else Path(done[-1].path).name
            raise RepairRefused(
                f"The repaired file {name} changed before its tags were written, so nothing "
                "was written.",
                paths=() if source is None else (source.source.path,),
            )
    return left_out


def _playlist_edit_paths(manifest: MutationManifest) -> tuple[str, ...]:
    return tuple(str(edit.path) for edit in manifest.playlist_edits)


def _out_of_reach(
    confirmed: Sequence[MutationManifest],
    rebuilt: Sequence[MutationManifest],
    problems: Iterable[PlaylistProblem],
) -> tuple[Path, ...]:
    """0.8.64: the confirmed playlist edits the rebuilt write lacks inside a library folder the
    rebuilt search could not look in (a folder problem: never one that asks for a choice).

    Review fix (T1014b): and that the search could not reach (:func:`_reached`)."""

    folders = [
        (normalize_path(problem.path), problem.reached_below)
        for problem in problems
        if not problem.needs_choice and problem.path is not None
    ]
    if not folders:
        return ()
    kept = {normalize_path(Path(path)) for item in rebuilt for path in _playlist_edit_paths(item)}
    found: dict[str, Path] = {}
    for item in confirmed:
        for path in _playlist_edit_paths(item):
            key = normalize_path(Path(path))
            if key in kept or key in found:
                continue
            if any(_inside(key, folder) for folder, _reached_below in folders) and not _reached(
                key, folders
            ):
                found[key] = Path(path)
    return tuple(found.values())


def _inside(key: str, folder: str) -> bool:
    return key.startswith(folder.rstrip(os.sep) + os.sep)


def _reached(key: str, folders: Sequence[tuple[str, tuple[tuple[str, bool], ...] | None]]) -> bool:
    """0.8.64 (review fix): whether the rebuilt search reached the playlist ``key``, by its own
    evidence: a saved library folder it went through holds the playlist (directly, or below it
    when it includes subfolders) and no folder it could not look in lies between them. A folder
    problem without the search's evidence counts as reached: the exact plan is never waived on
    a notice alone."""

    parent = os.path.dirname(key)
    failed = [folder for folder, _below in folders]
    for folder, below in folders:
        if below is None:
            if _inside(key, folder):
                return True
            continue
        for root_path, recursive in below:
            root = normalize_path(Path(root_path))
            if not (parent == root or (recursive and _inside(parent, root))):
                continue
            if not any(
                (other == root or _inside(other, root))
                and (parent == other or _inside(parent, other))
                for other in failed
            ):
                return True
    return False


def _without_playlists(document: dict[str, Any], left_out: set[str]) -> dict[str, Any]:
    """A manifest's write without the playlist edits left out. Which other members' moves a
    playlist edit groups (its departures and the shared Undo) follows from the edits that stay,
    which are compared exactly, so they are not compared again."""

    edits = [
        edit
        for edit in document.get("playlist_edits", ())
        if normalize_path(Path(str(edit["original"]["identity"]["path"]))) not in left_out
    ]
    trimmed = {
        key: value
        for key, value in document.items()
        if key not in {"playlist_edits", "playlist_departures", "playlist_bulk_undo"}
    }
    if edits:
        trimmed["playlist_edits"] = edits
    return trimmed


def unreached_playlists_words(paths: Sequence[Path]) -> str:
    """0.8.64: the Apply's note for confirmed playlists left out because their folder couldn't be
    searched by the time of the write ("" when none)."""

    if not paths:
        return ""
    names = ", ".join(path.name for path in paths[:3])
    if len(paths) > 3:
        names += f" and {len(paths) - 3:,} more"
    if len(paths) == 1:
        return (
            f"Playlists: {names} wasn't changed because its folder couldn't be searched by the "
            "time of the write."
        )
    return (
        f"Playlists: {names} weren't changed because their folders couldn't be searched by the "
        "time of the write."
    )


def require_same_playlist_problems(
    confirmed: Sequence[PlaylistProblem], rebuilt: Sequence[PlaylistProblem]
) -> str:
    """Refuse when the playlist problems found again on the repaired bytes are not the ones the
    confirmation acknowledged (its "Leave these playlists unchanged" choice).

    0.8.63: the exact manifests bind every planned playlist edit, but a problem that takes away
    no edit changes no manifest, so ``require_same_write`` cannot see it, and a confirmation that
    never showed it never covered it. The problems are compared by what the confirmation binds
    (path and reason), in any order; a new one or one no longer found refuses the batch before
    any tag or path write, and the caller puts every repair back.

    0.8.64 (a folder that can't be searched never blocks Apply or the other
    playlists): only the problems that ask for the choice are compared (a playlist that cannot
    be read or changed, the line past the list's limit). A library folder the search could not
    look in that appears or disappears between the confirmation and the write never refuses it;
    the words returned say so for the Apply's History line ("" when no folder changed)."""

    def key(problem: PlaylistProblem) -> tuple[str | None, str]:
        return (None if problem.path is None else normalize_path(problem.path), problem.reason)

    def unmatched(
        left: Sequence[PlaylistProblem], right: Sequence[PlaylistProblem]
    ) -> list[PlaylistProblem]:
        pool: dict[tuple[str | None, str], int] = {}
        for problem in right:
            pool[key(problem)] = pool.get(key(problem), 0) + 1
        found: list[PlaylistProblem] = []
        for problem in left:
            if pool.get(key(problem), 0):
                pool[key(problem)] -= 1
            else:
                found.append(problem)
        return found

    asking_confirmed = [problem for problem in confirmed if problem.needs_choice]
    asking_rebuilt = [problem for problem in rebuilt if problem.needs_choice]
    new = unmatched(asking_rebuilt, asking_confirmed)
    gone = unmatched(asking_confirmed, asking_rebuilt)
    if new:
        raise RepairRefused(
            "After the repairs, the playlist search found a problem the confirmation did not "
            f"include ({_playlist_problem_words(new)}), so nothing was written. Preview again "
            "to confirm the playlists."
        )
    if gone:
        raise RepairRefused(
            "After the repairs, the playlist search no longer found a problem the confirmation "
            f"included ({_playlist_problem_words(gone)}), so nothing was written. Preview again "
            "to confirm the playlists."
        )
    folders_confirmed = [problem for problem in confirmed if not problem.needs_choice]
    folders_rebuilt = [problem for problem in rebuilt if not problem.needs_choice]
    return folder_change_words(
        unmatched(folders_rebuilt, folders_confirmed),
        unmatched(folders_confirmed, folders_rebuilt),
    )


def folder_change_words(
    appeared: Sequence[PlaylistProblem], disappeared: Sequence[PlaylistProblem]
) -> str:
    """0.8.64: History's words for library folders the playlist search could not look in that
    appeared or disappeared after the confirmation ("" when none)."""

    parts: list[str] = []
    if appeared:
        count = len(appeared)
        parts.append(
            f"after the confirmation, {count:,} more library folder"
            f"{'' if count == 1 else 's'} couldn't be searched, so any playlists there weren't "
            f"checked ({_playlist_problem_words(appeared)})"
        )
    if disappeared:
        count = len(disappeared)
        parts.append(
            f"{count:,} library folder{'' if count == 1 else 's'} the confirmation listed "
            f"could be searched by the time of the write ({_playlist_problem_words(disappeared)})"
        )
    return f"Playlists: {'; '.join(parts)}." if parts else ""


def _playlist_problem_words(problems: Sequence[PlaylistProblem]) -> str:
    """Up to three playlist problems, each by its name (never its full path) and reason."""

    def words(problem: PlaylistProblem) -> str:
        reason = " ".join(problem.reason.split()).rstrip(".")
        if problem.path is None:
            return reason
        label = {"folder": "library folder ", "playlist": "playlist "}.get(problem.kind, "")
        return f"{label}{problem.path.name or problem.path}: {reason}"

    shown = "; ".join(words(problem) for problem in problems[:3])
    return shown + (f"; and {len(problems) - 3:,} more" if len(problems) > 3 else "")


def kept_words(
    kept: Sequence[DoneRepair], problems: Sequence[str] = (), unrestored: Sequence[str] = ()
) -> str:
    """0.8.61: what a Pause or Cancel of the repairs left, in plain words. 0.8.64: and each file
    left out earlier that is not back as it was (``unrestored``: its name and its words)."""

    files = len({normalize_path(repair.path) for repair in kept})
    words = (
        ""
        if not files and (unrestored or problems)
        else " Nothing was repaired."
        if not files
        else " The damaged file repaired so far stays repaired, with its Undo in Activity."
        if files == 1
        else f" The {files:,} damaged files repaired so far stay repaired, each with its Undo in "
        "Activity."
    )
    if problems:
        words += " Putting back the file whose repair was under way failed: " + _sentences(problems)
    if unrestored:
        words += " " + _sentences(unrestored)
    return words


def _sentences(problems: Sequence[str]) -> str:
    return " ".join(
        problem if problem.rstrip().endswith((".", "!", "?")) else problem.rstrip() + "."
        for problem in problems
    )


def batch_refusal_words(message: str, outcome: PutBack, *, unrestored: Sequence[str] = ()) -> str:
    """0.8.63: a batch refused after its repairs, with the tags' and the repairs' outcomes said
    apart: "Bulk Apply wrote nothing" only when every repair was put back; else "No tags were
    written" and which repair could not be put back.

    0.8.64 (T1010b): from what the files are after the put-back (``outcome``, read from them),
    and ``unrestored``: each member left out earlier that is not back as it was, in its own words
    (:meth:`RepairBatch.unrestored_notes`), said unless ``message`` already says them."""

    if outcome.restored and not unrestored:
        return f"Bulk Apply wrote nothing: {message} Every repair was put back."
    words = f"No tags were written: {message}" + ("" if outcome.restored else outcome.words())
    missing = [note for note in unrestored if note not in words]
    return words + (" " + _sentences(missing) if missing else "")


def repair_and_rebuild(
    service: AutomationService,
    plan: DamagePlan,
    confirmed: MutationManifest,
    rebuild: Callable[[], MutationManifest],
    *,
    check: Callable[[MutationManifest], None] | None = None,
    reservation: ApplyReservation | None = None,
    rebuilt_problems: Callable[[], Sequence[PlaylistProblem]] | None = None,
    note: Callable[[str], None] | None = None,
) -> tuple[MutationManifest, tuple[DoneRepair, ...]]:
    """Run one confirmed file's repairs, then rebuild its write on the repaired bytes: it must be
    the confirmed write (``require_same_write``) and pass ``check`` (the write's rehearsal). Any
    refusal puts every repair back and raises :class:`RepairRefused`; any other error puts them
    back and propagates.

    0.8.64 (review fix): ``rebuilt_problems`` gives the rebuilt search's playlist problems (after
    ``rebuild``); a confirmed playlist whose folder it could not look in is left out, and
    ``note`` hears so."""

    repairs = run_repairs(service, plan, expected=confirmed.source, reservation=reservation)
    try:
        fresh = rebuild()
        out_of_reach = require_same_write(
            [confirmed],
            [fresh],
            {normalize_path(plan.path): repairs},
            () if rebuilt_problems is None else rebuilt_problems(),
        )
        if out_of_reach and note is not None:
            note(unreached_playlists_words(out_of_reach))
        if check is not None:
            check(fresh)
    except RepairRefused as refused:
        # 0.8.64 (T1010b): what the file is after the put-back, read from it.
        outcome = put_back(service, repairs, reservation=reservation)
        raise RepairRefused(
            refused.message + outcome.words(),
            undo_problems=outcome.problems,
            restored=outcome.back,
        ) from None
    except BaseException as error:
        undo_for_error(service, repairs, error, written=False, reservation=reservation)
        raise
    return fresh, repairs


def undo_for_error(
    service: AutomationService,
    repairs: Sequence[DoneRepair],
    error: BaseException,
    *,
    written: bool,
    reservation: ApplyReservation | None = None,
    unrestored: Sequence[str] = (),
) -> None:
    """0.8.64: put back the repairs made for a write that stopped with ``error``; the caller then
    raises ``error``. When one could not be put back, a :class:`MetadataMutationError` saying so
    is raised instead (from ``error``), so no surface reads "Nothing was written" over a repair
    that stayed. ``written``: the tag write had begun (its own words stand, less "Nothing was
    written"); before it, no tags were written.

    0.8.64: ``unrestored``, each file the batch left out earlier that is not back as it was, in
    its own words (:meth:`RepairBatch.unrestored_notes`): said too, unless ``error`` says it."""

    missing = [note for note in unrestored if note not in str(error)]
    if not repairs and not missing:
        return
    # 0.8.64 (T1010b): from what the files are after the put-back, read from them.
    outcome = put_back(service, repairs, reservation=reservation) if repairs else PutBack()
    if (not outcome.restored or missing) and isinstance(error, Exception):
        words = stopped_words(
            str(error) or type(error).__name__, outcome, written=written, unrestored=missing
        )
        reworded = _reworded(error, words)
        if reworded is not None:
            # 0.8.64: the same error with the new words, so a batch that needs a recovery check
            # still says so (its type and fields: the HTTP 409, the run's error, browser Review).
            raise reworded from error.__cause__
        raise MetadataMutationError(words) from error


def _reworded(error: Exception, words: str) -> Exception | None:
    """0.8.64: a copy of a tag write's own error (``MetadataMutationError`` or
    ``BulkMetadataMutationError``) with ``words`` as its message and every field kept; None for
    any other error, or one whose message is not its words."""

    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError

    if not isinstance(error, (MetadataMutationError, BulkMetadataMutationError)):
        return None
    try:
        copy = type(error).__new__(type(error))
        copy.__dict__.update(error.__dict__)
        copy.args = (words,)
    except Exception:
        return None
    return copy if str(copy) == words else None


def stopped_words(
    message: str, outcome: PutBack, *, written: bool, unrestored: Sequence[str] = ()
) -> str:
    """0.8.64: a stopped write's words once a repair made for it could not be put back, or its
    file is not back as it was (see :func:`undo_for_error`), then each file left out earlier
    that is not back (``unrestored``)."""

    text = " ".join(message.split())
    for lead in ("Nothing was written: ", "Bulk Apply wrote nothing: "):
        if text.startswith(lead):
            text = text[len(lead) :]
    text = text.rstrip(" .") + "."
    text = "No tags were written: " + text if not written else text[:1].upper() + text[1:]
    # "Every repair was put back" never stands beside a file that is not back.
    text += "" if outcome.restored and unrestored else outcome.words()
    return text + (" " + _sentences(unrestored) if unrestored else "")


def refused_error(
    path: Path,
    message: str,
    codes: Sequence[str] = (),
    *,
    reason: WriteRefusalReason = "damaged_source",
) -> WriteRefusedError:
    """A skipped file as the structured refusal every interface reports (HTTP 409). 0.8.64: an
    unknown audit's is ``integrity_outdated``, with the check as its next step."""

    if reason == "integrity_outdated":
        return WriteRefusedError(
            path, WriteRefusal(reason=reason, message=message, next_step=_recheck_step(path))
        )
    return WriteRefusedError(
        path, WriteRefusal(reason="damaged_source", message=message, damage_codes=tuple(codes))
    )


# -- Undo together -------------------------------------------------------------------------------


def repairs_before(service: AutomationService, path: Path, sha256: str) -> tuple[DoneRepair, ...]:
    """The repairs that produced the exact bytes ``sha256`` of ``path``, oldest first: each
    repair's result is the next one's start (the trim, then the header). Only repairs that can be
    undone are listed (``application/repair_chain``)."""

    from beatneat.application.repair_chain import chain_to, repair_records

    records = repair_records(service.session_factory, [str(path)]).get(normalize_path(path), [])
    return tuple(
        DoneRepair(
            path=Path(item.path),
            kind=item.kind,
            operation_id=item.operation_id,
            text=(
                f"Repair: trim 1 truncated final frame ({item.removed_bytes or 0:,} bytes)"
                if item.kind == "final_frames"
                else "Convert first (lossy): MPEG Layer II to MP3"
                if item.kind == "mp2_conversion"
                else TOOL_NAMES[item.kind]
            ),
            before_sha256=item.before_sha256,
            after_sha256=item.after_sha256,
        )
        for item in chain_to(records, sha256)
    )


__all__ = [
    "FINDING_REPAIRS",
    "REPAIR_FIRST",
    "SETTING_PATH",
    "SKIP",
    "TOOL_NAMES",
    "UNCHECKED",
    "UNDO_OPERATIONS",
    "DamagePlan",
    "DoneRepair",
    "LeftChanged",
    "PutBack",
    "RepairBatch",
    "RepairInterrupted",
    "RepairRefused",
    "RepairStep",
    "confirmation",
    "folder_change_words",
    "is_layer_ii_under_mp3",
    "kept_words",
    "layer_ii_mode",
    "manifest_intent",
    "needs_plan",
    "plan_conversion",
    "plan_damage",
    "plan_paths",
    "put_back",
    "read_put_back",
    "recheck",
    "refused_error",
    "repair_and_rebuild",
    "repairs_before",
    "require_same_playlist_problems",
    "require_same_write",
    "run_batch",
    "run_repairs",
    "stopped_words",
    "stored_damage",
    "undo_done",
    "undo_for_error",
]
