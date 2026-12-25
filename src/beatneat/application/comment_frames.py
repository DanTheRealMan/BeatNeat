"""ID3v2 comment frames earlier writes copied from the ID3v1 trailer: audit and plan (0.7.57).

Until 0.7.56 every ID3 write loaded the tag with Mutagen's ``load_v1`` merge, which adds the
trailer's comment to the ID3v2 view as a frame ``COMM:ID3v1 Comment:eng`` when the tag has none,
and saved that view: the trailer's comment became a real ID3v2 frame, unseen by the preservation
check (which merged the same way). 0.7.56 fixed the cause and left the frames in place. This audit
finds them in the files the tool wrote and proves, from evidence of the file before the tool's
writes, which of them a tool write added; the repair removes exactly those.

**Population.** A current inventory MP3/MP2 file a committed, not undone metadata or cover write
of the tool produced (``credits_audit.credit_files``) whose ID3v2 tag, read without the trailer
merged in, holds a ``COMM:ID3v1 Comment:eng`` frame. Files without such a frame are counted only.

**Lineage.** The tool's writes that produced the file, newest first (``credits_audit.chain_of``),
kept only while their bytes link (each write started from exactly the bytes the one before it
produced: size and SHA-256), so nothing but tool writes touched the file since the oldest write
used. The file itself must still be exactly what the newest write produced.

**Evidence** of the file before one of those writes, oldest write first: its journaled
before-state (0.7.54 on), its retained backup or a byte-identical copy of its original in the
library (``credits_audit``). A retained backup or a copy shows the ID3v2 tag exactly. A journaled
before-state does not say how it was read, and until 0.7.56 the capture merged the trailer in: the
frame's absence there is proof (a merged view lists the frame whenever the file held it), its
presence is not (``ambiguous_evidence``), nor is the absence in a before-state that omitted items
for its size bound.

**Rule.** ``copied`` when evidence proves the frame absent before a write of the lineage, the
frame now holds exactly one value, and that value is the evidence trailer's comment as Mutagen's
merge reads it (``id3_writer.merged_v1_comment``). The repair removes the frame only while the
file's trailer still holds that comment (the user's rule: the frame's value equals the file's
ID3v1 comment), so the comment is never lost. When an earlier save emptied the trailer's comment
(before 0.7.54) the frame is the file's only copy: with ``comment_frames_restore_trailer`` (on)
the same write puts the evidence's comment back into the trailer exactly and removes the frame;
off, the file is named ``trailer_comment_emptied`` and left alone. Without a trailer the frame is
kept (``id3v1_trailer_missing``). ``already_present``: exact evidence shows the frame before the
tool's writes; it is kept. ``unproven``: no evidence decides it, or the comments differ.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.credits_audit import (
    AuditedFile,
    Hasher,
    JournalWrite,
    audio_window,
    copy_candidates,
    sha256_file,
    snapshot_from_before_state,
)
from beatneat.audio import tag_preservation
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.id3_writer import (
    COPIED_V1_COMMENT_KEY,
    copied_v1_comment_refusal,
    id3v1_comment_refusal,
    merged_v1_comment,
)
from beatneat.audio.tag_preservation import TagSnapshot
from beatneat.db.repositories import normalize_path

COMMENT_FRAMES_AUDIT_VERSION: Final = "comment-frames-audit-v1"
FRAME_ITEM_KEY: Final = f"ID3:{COPIED_V1_COMMENT_KEY}"
_TRAILER_COMMENT: Final = "ID3v1:comment"
_TRAILER_PRESENT: Final = "ID3v1:present"
_ID3_FORMATS: Final = frozenset({"mp3", "mp2"})
MAX_READ_WORKERS: Final = 8

type FrameStatus = Literal[
    "copied",
    "already_present",
    "unproven",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
]
STATUSES: Final[tuple[str, ...]] = (
    "copied",
    "already_present",
    "unproven",
    "changed_since_scan",
    "changed_since_write",
    "unreadable",
)
DEFAULT_ITEM_STATUSES: Final[tuple[str, ...]] = (
    "copied",
    "unproven",
    "changed_since_scan",
    "changed_since_write",
)
STATUS_MESSAGES: Final[dict[str, str]] = {
    "copied": (
        "Evidence of the file before the tool's writes has no such frame, and the frame holds "
        "exactly the ID3v1 comment: a tool write copied it from the trailer. A repair removes it."
    ),
    "already_present": (
        "Evidence shows the file held this frame before the tool's writes; it is kept."
    ),
    "unproven": (
        "No evidence proves that a tool write added the frame (see the reason); it is kept."
    ),
    "changed_since_scan": (
        "The file changed after the last scan; it is not touched. Scan its folder, then check "
        "again."
    ),
    "changed_since_write": (
        "The file is no longer exactly what the tool's last write produced; it is left alone."
    ),
    "unreadable": "The file or its evidence could not be read.",
}
# Why a frame is ``unproven``, or why a ``copied`` frame is not removed.
REASON_MESSAGES: Final[dict[str, str]] = {
    "no_evidence": (
        "No evidence of the file before the tool's writes remains (no journaled tags, retained "
        "backup or byte-identical copy), or the writes' bytes do not link."
    ),
    "ambiguous_evidence": (
        "The only evidence is the tags BeatNeat journaled before a write: older versions "
        "read them with the ID3v1 trailer merged in, so they list the trailer's comment as this "
        "frame whether or not the file held it."
    ),
    "different_comment": (
        "The frame's value is not the comment of the evidence's ID3v1 trailer, or the file's "
        "trailer now holds another comment."
    ),
    "not_a_copied_comment": (
        "The frame does not hold exactly one value a copied ID3v1 comment can have (1-30 "
        "Latin-1 characters)."
    ),
    "trailer_comment_emptied": (
        "An earlier save emptied the ID3v1 trailer's comment, so the frame is the file's only "
        "copy of it. Restoring it is off (Settings > Backups and recovery > Writes > Restore the "
        "comment with a copied frame); the frame is kept."
    ),
    "id3v1_trailer_missing": (
        "The file has no ID3v1 trailer, so the frame is the file's only copy of the comment; a "
        "repair never adds a trailer, and the frame is kept."
    ),
    "id3v1_comment_not_writable": (
        "An earlier save emptied the ID3v1 trailer's comment, and the evidence's comment does "
        "not fit the trailer exactly; the frame is kept."
    ),
}


def reason_documents(codes: Sequence[str]) -> list[dict[str, str]]:
    return [{"code": code, "message": REASON_MESSAGES.get(code, code)} for code in codes]


@dataclass(frozen=True, slots=True)
class FrameEvidence:
    """The file before ``write``: whether its ID3v2 tag held the frame, and its trailer."""

    kind: Literal["journal_before_state", "retained_backup", "byte_identical_copy"]
    write: JournalWrite
    path: str | None
    snapshot: TagSnapshot
    trailer_merged: bool = False
    omitted: int = 0

    @property
    def frame_present(self) -> bool:
        return FRAME_ITEM_KEY in self.snapshot.values_by_key()

    @property
    def proves_absence(self) -> bool:
        return not self.frame_present and self.omitted == 0

    @property
    def proves_presence(self) -> bool:
        return self.frame_present and not self.trailer_merged

    @property
    def trailer_comment_text(self) -> str | None:
        return _trailer_text(self.snapshot)

    def document(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "operation_id": self.write.operation_id,
            "occurred_at": self.write.occurred_at,
            "frame_present": self.frame_present,
            "trailer_merged_capture": self.trailer_merged,
            "trailer_comment": self.trailer_comment_text,
        }


@dataclass(frozen=True, slots=True)
class FramePlan:
    """What a repair writes: the frame removed, and the trailer comment restored if emptied."""

    value: str
    restore_trailer_comment: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "remove_frame": COPIED_V1_COMMENT_KEY,
            "value": self.value,
            "restore_trailer_comment": self.restore_trailer_comment,
        }

    def changes(self) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = [
            {"field": COPIED_V1_COMMENT_KEY, "before": [self.value], "after": []}
        ]
        if self.restore_trailer_comment is not None:
            changes.append(
                {
                    "field": _TRAILER_COMMENT,
                    "before": [],
                    "after": [self.restore_trailer_comment],
                }
            )
        return changes


@dataclass(slots=True)
class CommentFrameItem:
    record_id: int
    path: Path
    status: FrameStatus
    reason: str | None
    chain: list[JournalWrite]
    value: str | None = None
    trailer_present: bool = False
    trailer_comment: str | None = None
    evidence: FrameEvidence | None = None
    plan: FramePlan | None = None
    not_repaired: list[str] = field(default_factory=list)

    @property
    def repairable(self) -> bool:
        return self.status == "copied" and self.plan is not None

    def document(self) -> dict[str, Any]:
        media_format = media_format_for_path(self.path)
        codes = [code for code in (self.reason, *self.not_repaired) if code]
        return {
            "path": str(self.path),
            "record_id": self.record_id,
            "format": None if media_format is None else media_format.key,
            "status": self.status,
            "status_message": STATUS_MESSAGES[self.status],
            "reason": self.reason,
            "frame": {"key": COPIED_V1_COMMENT_KEY, "value": self.value},
            "trailer": {"present": self.trailer_present, "comment": self.trailer_comment},
            "writes": [write.document() for write in self.chain],
            "evidence": None if self.evidence is None else self.evidence.document(),
            "planned": None if self.plan is None else self.plan.document(),
            "not_repaired": list(self.not_repaired),
            "reasons": reason_documents(codes),
            "repairable": self.repairable,
        }


@dataclass(slots=True)
class AuditResult:
    items: list[CommentFrameItem]
    files_audited: int = 0
    files_without_frame: int = 0
    files_not_id3: int = 0


def _trailer_text(snapshot: TagSnapshot) -> str | None:
    values = snapshot.values_by_key().get(_TRAILER_COMMENT, [])
    if len(values) != 1:
        return None
    try:
        texts = tag_preservation.item_texts(values[0])
    except (TypeError, ValueError):
        return None
    return texts[0] if len(texts) == 1 else None


def _single_value(snapshot: TagSnapshot) -> str | None:
    values = snapshot.values_by_key().get(FRAME_ITEM_KEY, [])
    if len(values) != 1:
        return None
    try:
        texts = tag_preservation.item_texts(values[0])
    except (TypeError, ValueError):
        return None
    return texts[0] if len(texts) == 1 else None


def linked_writes(chain: Sequence[JournalWrite]) -> list[JournalWrite]:
    """The newest writes of ``chain`` (newest first) whose bytes link to the one before."""

    linked: list[JournalWrite] = list(chain[:1])
    for newer, older in pairwise(chain):
        if (
            older.after_sha256 is None
            or older.after_size != newer.before_size
            or older.after_sha256 != newer.before_sha256
        ):
            break
        linked.append(older)
    return linked


def matches_last_write(path: Path, write: JournalWrite, hasher: Hasher) -> bool:
    """Whether the file is what the write produced; ``OSError`` when it cannot be read (0.9.9)."""

    info = path.stat()
    if write.after_size is None or info.st_size != write.after_size:
        return False
    if write.after_modified_time_ns == info.st_mtime_ns:
        return True
    return write.after_sha256 is not None and hasher(str(path)) == write.after_sha256


def _capture(path: str, suffix: str) -> TagSnapshot | None:
    try:
        return tag_preservation.capture(path, suffix)
    except Exception:
        return None


def _size(path: str) -> int | None:
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def evidence_for(
    writes_oldest_first: Sequence[JournalWrite],
    suffix: str,
    *,
    copies: Callable[[JournalWrite], Sequence[str]],
    current_window: bytes | None,
    hasher: Hasher = sha256_file,
    window: Callable[[str], bytes | None] = audio_window,
) -> Iterator[FrameEvidence]:
    """Every piece of evidence, oldest write first, read lazily (hashes only when reached)."""

    for write in writes_oldest_first:
        state = write.before_state
        if state is not None:
            snapshot = snapshot_from_before_state(state)
            if snapshot is not None:
                # The document does not record how it was read; 0.7.54 and 0.7.55 read it
                # with the trailer merged in, so it proves the frame's absence only.
                yield FrameEvidence(
                    "journal_before_state",
                    write,
                    None,
                    snapshot,
                    trailer_merged=True,
                    omitted=int(state.get("omitted", 0) or 0),
                )
        if (
            write.backup
            and _size(write.backup) == write.before_size
            and hasher(write.backup) == write.before_sha256
        ):
            backup = _capture(write.backup, suffix)
            if backup is not None:
                yield FrameEvidence("retained_backup", write, write.backup, backup)
        for candidate in copies(write):
            if _size(candidate) != write.before_size:
                continue
            if current_window is not None:
                other = window(candidate)
                if other is not None and other != current_window:
                    continue
            if hasher(candidate) == write.before_sha256:
                copy = _capture(candidate, suffix)
                if copy is not None:
                    yield FrameEvidence("byte_identical_copy", write, candidate, copy)


def audit_file(
    item: AuditedFile,
    *,
    copies_by_size: Mapping[int, list[str]],
    hasher: Hasher = sha256_file,
    restore_trailer: bool = True,
) -> CommentFrameItem | Literal["not_id3"] | None:
    """Classify one written file; ``None`` when it holds no such frame (read-only)."""

    path = item.path
    media_format = media_format_for_path(path)
    if media_format is None or media_format.key not in _ID3_FORMATS:
        return "not_id3"
    chain = item.chain
    current = _capture(str(path), path.suffix)
    if current is None:
        return CommentFrameItem(item.record_id, path, "unreadable", None, chain)
    present = current.values_by_key()
    if FRAME_ITEM_KEY not in present:
        return None
    value = _single_value(current)
    trailer_present = _TRAILER_PRESENT in present
    trailer_comment = merged_v1_comment(_trailer_text(current))

    def result(
        status: FrameStatus,
        reason: str | None = None,
        *,
        evidence: FrameEvidence | None = None,
        plan: FramePlan | None = None,
        not_repaired: Sequence[str] = (),
    ) -> CommentFrameItem:
        return CommentFrameItem(
            item.record_id,
            path,
            status,
            reason,
            chain,
            value=value,
            trailer_present=trailer_present,
            trailer_comment=trailer_comment,
            evidence=evidence,
            plan=plan,
            not_repaired=list(not_repaired),
        )

    if not chain or not matches_last_write(path, chain[0], hasher):
        return result(item.changed_status())
    if value is None or copied_v1_comment_refusal(value) is not None:
        return result("unproven", "not_a_copied_comment")
    own = {normalize_path(Path(write.source)) for write in chain} | {
        normalize_path(Path(write.target)) for write in chain
    }
    own.add(normalize_path(path))

    def copies(write: JournalWrite) -> list[str]:
        return [
            candidate
            for candidate in copies_by_size.get(write.before_size, [])
            if normalize_path(Path(candidate)) not in own
        ]

    ambiguous = False
    decided: FrameEvidence | None = None
    for evidence in evidence_for(
        list(reversed(linked_writes(chain))),
        path.suffix,
        copies=copies,
        current_window=audio_window(str(path)),
        hasher=hasher,
    ):
        if evidence.proves_absence or evidence.proves_presence:
            decided = evidence
            break
        ambiguous = ambiguous or evidence.frame_present
    if decided is None:
        return result("unproven", "ambiguous_evidence" if ambiguous else "no_evidence")
    if decided.proves_presence:
        return result("already_present", evidence=decided)
    evidence_comment = decided.trailer_comment_text
    if merged_v1_comment(evidence_comment) != value:
        return result("unproven", "different_comment", evidence=decided)
    if trailer_comment == value:
        return result("copied", evidence=decided, plan=FramePlan(value))
    if trailer_comment is not None:
        return result("unproven", "different_comment", evidence=decided)
    if not trailer_present:
        return result("copied", evidence=decided, not_repaired=["id3v1_trailer_missing"])
    if not restore_trailer:
        return result("copied", evidence=decided, not_repaired=["trailer_comment_emptied"])
    if evidence_comment is None or id3v1_comment_refusal(evidence_comment) is not None:
        return result("copied", evidence=decided, not_repaired=["id3v1_comment_not_writable"])
    return result(
        "copied",
        evidence=decided,
        plan=FramePlan(value, restore_trailer_comment=evidence_comment),
    )


def audit_files(
    session_factory: sessionmaker[Session],
    files: Sequence[AuditedFile],
    *,
    hasher: Hasher = sha256_file,
    workers: int = MAX_READ_WORKERS,
    restore_trailer: bool = True,
    copies_by_size: Mapping[int, list[str]] | None = None,
) -> AuditResult:
    """Audit ``files`` in bounded parallel lanes (read-only). ``copies_by_size`` as in
    ``credits_audit.audit_files``."""

    result = AuditResult(items=[], files_audited=len(files))
    if not files:
        return result
    copies = copy_candidates(session_factory, files) if copies_by_size is None else copies_by_size

    def audit_one(item: AuditedFile) -> CommentFrameItem | Literal["not_id3"] | None:
        # One file the audit cannot classify is reported, never ends the whole audit.
        try:
            return audit_file(
                item, copies_by_size=copies, hasher=hasher, restore_trailer=restore_trailer
            )
        except (OSError, ValueError) as error:
            return CommentFrameItem(
                item.record_id, item.path, "unreadable", type(error).__name__, item.chain
            )

    with ThreadPoolExecutor(
        max_workers=max(1, min(workers, len(files))), thread_name_prefix="comment-frames"
    ) as pool:
        for outcome in pool.map(audit_one, files):
            if outcome is None:
                result.files_without_frame += 1
            elif outcome == "not_id3":
                result.files_not_id3 += 1
            else:
                result.items.append(outcome)
    return result


def summarize(result: AuditResult) -> dict[str, Any]:
    items = result.items
    by_status = Counter(item.status for item in items)
    by_reason = Counter(item.reason for item in items if item.reason)
    by_evidence = Counter(item.evidence.kind for item in items if item.evidence is not None)
    return {
        "audit_version": COMMENT_FRAMES_AUDIT_VERSION,
        "files_audited": result.files_audited,
        "files_not_id3": result.files_not_id3,
        "files_without_frame": result.files_without_frame,
        "files_with_frame": len(items),
        "by_status": dict(sorted(by_status.items())),
        "by_reason": dict(sorted(by_reason.items())),
        "by_evidence": dict(sorted(by_evidence.items())),
        "not_repaired": dict(Counter(code for item in items for code in item.not_repaired)),
        "repairable": sum(1 for item in items if item.repairable),
        "trailer_comments_restored": sum(
            1
            for item in items
            if item.repairable
            and item.plan is not None
            and item.plan.restore_trailer_comment is not None
        ),
    }


__all__ = [
    "COMMENT_FRAMES_AUDIT_VERSION",
    "DEFAULT_ITEM_STATUSES",
    "FRAME_ITEM_KEY",
    "REASON_MESSAGES",
    "STATUSES",
    "STATUS_MESSAGES",
    "AuditResult",
    "CommentFrameItem",
    "FrameEvidence",
    "FramePlan",
    "audit_file",
    "audit_files",
    "evidence_for",
    "linked_writes",
    "matches_last_write",
    "summarize",
]
