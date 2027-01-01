"""Write the covers approvals saved, from every route that applies approved tags (0.8.65 review).

The cover an approval saved in Review is embedded
whichever way the approved tags are applied. That means the desktop as the writer, the desktop
applying through the automation server (which then holds writing), Review in a browser, the
automation apply operations and a Bulk Apply an agent started. The steps live here, so the
desktop and the server run the same ones:

* ``write_saved_covers`` takes the covers a write owes (``saved_covers.covers_waiting_after_apply``
  for an Apply's files, ``owed_saved_covers`` for all of them) and handles them one after the
  other. For each file it:
  * checks the file is still the one the Apply left (``require_as_applied``: its size and time
    as the Library records them);
  * takes the picture from the reviewed-cover store;
  * prepares it for the file (``prepare``: the caller's image rule);
  * checks the saved cover is still the track's (``REPLACED`` otherwise), then authorizes and
    binds the cover write;
  * writes it through ``write_one`` (verified backup, journal, Undo);
  * settles the decision, so it no longer waits.
* A file that fails is listed with its reason and its cover stays saved; the others are written.
  ``fatal`` names a failure that ends the run (the writer lease refused).

Where a route cannot write (embedding off, no backup folder, writing held elsewhere), nothing
here runs: the row reads **Applied · Cover waiting**, Activity lists the cover, and a person's
**Write them now** writes it.

0.8.65 verification:
* the Cover field write policy (Settings) holds on every route: each file is checked before its
  backup (``policy``), and a cover the policy keeps out stays owed with the reason;
* a start-up catch-up writes only the covers an Apply's confirmation listed and that were then
  held or failed (``catch_up_saved_covers``, ``application/saved_cover_marks``); every other
  owed cover waits for Write them now;
* the write is given the file's exact identity as it was checked (size, time and SHA-256), so a
  change between the check and the write refuses it.

Nothing here asks a provider: the picture is the one the approval kept.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationError,
    ArtworkMutationReceipt,
    ArtworkProvenance,
    receipt_from_committed_event,
)
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.reviewed_cover_store import ReviewedCoverStore
from beatneat.application.saved_covers import (
    SavedCover,
    _inventory,
    covers_waiting_after_apply,
    owed_saved_cover_paths,
    saved_cover_for,
    settle_embedded,
    stored_payload,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    ArtworkExecutionSnapshotRepository,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.reviewer_decision_repository import (
    EMBEDDED_BY_KEY,
    ReviewerDecision,
    ReviewerDecisionRepository,
)
from beatneat.media_reads import read_slot
from beatneat.providers.artwork import ArtworkImageBytes

_LOGGER = logging.getLogger(__name__)

# What a saved cover is prepared with for its file: the caller's image rule (the desktop's or
# the server's, each the one its own cover writes use).
PrepareCover = Callable[[ArtworkImageBytes, Path], EmbeddedArtwork]
# One cover write: verified backup, journal and Undo; the receipt, and whether the Library's
# update of the file is still pending. The last argument is the file exactly as it was checked
# (0.8.65 verification): the write refuses a file that differs from it.
WriteCover = Callable[
    [
        SavedCover,
        EmbeddedArtwork,
        ArtworkProvenance,
        ArtworkMutationAuthorization,
        SourceIdentity | None,
    ],
    tuple[ArtworkMutationReceipt, bool],
]

NOT_KEPT = "the saved picture is no longer kept on this computer; choose the cover again"
GONE = "the file is no longer where its Apply left it; the cover stays saved"
CHANGED = "the file changed since its Apply. Scan it again"
# 0.8.65 second verification: the start-up catch-up writes only into the file exactly as the
# confirmed Apply left it; any other file's cover waits for a person.
NOT_AS_APPLIED = (
    "the file changed since its confirmed Apply, so its cover waits for Write them now in Activity"
)
REPLACED = "the saved cover changed; review it again"
# Reasons a cover waits rather than failed (a person's step, or a known state): the desktop says
# "Cover waiting: ..." for these, never that a transaction failed.
WAITING_PREFIX = "Cover waiting: "


def policy_refusal(policy: str, path: Path) -> str | None:
    """0.8.65 verification: why Settings' Cover field write policy keeps this file's cover, or
    None. A saved cover is a reviewer's own choice, so "Strong evidence only" lets it through;
    "Never change" never does, and "Fill only if empty" only for a file without a cover. Read
    before the backup (the file's embedded front cover, for Fill only if empty)."""

    from beatneat.domain.field_policies import POLICY_LABELS

    label = POLICY_LABELS.get(policy, policy)
    if policy == "never_change":
        return f"Cover is set to {label} in Settings"
    if policy == "fill_if_empty":
        from beatneat.audio.media import read_media_embedded_front_cover

        if read_media_embedded_front_cover(path) is not None:
            return f"Cover is set to {label} in Settings, and the file has a cover"
    return None


def waiting_reason(reason: str) -> bool:
    """Whether a saved cover's reason is a wait (the policy, a changed or moved file, a picture
    to choose again), not a failed write."""

    return reason in {CHANGED, GONE, NOT_AS_APPLIED, NOT_KEPT, REPLACED} or reason.startswith(
        "Cover is set to "
    )


@dataclass(slots=True)
class SavedCoverOutcome:
    """What one run of ``write_saved_covers`` did."""

    written: list[tuple[SavedCover, ArtworkMutationReceipt]] = field(default_factory=list)
    failed: list[tuple[SavedCover, str]] = field(default_factory=list)
    projection_pending: list[Path] = field(default_factory=list)
    cancelled: bool = False

    def sentence(self) -> str:
        """The run in plain words ("2 saved covers embedded; 1 could not be: ...")."""

        written = len(self.written)
        parts = [f"{written:,} saved cover{'' if written == 1 else 's'} embedded"]
        if self.failed:
            saved, reason = self.failed[0]
            parts.append(
                f"{len(self.failed):,} could not be and stay saved ({saved.path.name}: {reason})"
            )
        if self.cancelled:
            parts.append("the rest wait")
        return "; ".join(parts) + "."

    def document(self) -> dict[str, object]:
        return {
            "embedded": [
                {"path": str(saved.path), "operation_id": receipt.operation_id}
                for saved, receipt in self.written
            ],
            "embedded_count": len(self.written),
            "failed": [
                {"path": str(saved.path), "reason": reason} for saved, reason in self.failed
            ],
            "failed_count": len(self.failed),
            "projection_pending_paths": [str(path) for path in self.projection_pending],
            "cancelled": self.cancelled,
            "message": self.sentence(),
        }


def owed_saved_covers(session: Session) -> list[SavedCover]:
    """Every saved cover a write applied the tags of and no write embedded yet (a window that
    closed first, a job that held them, a route that could not write), while the file is still
    that Apply's result."""

    return covers_waiting_after_apply(session, owed_saved_cover_paths(session))


def catch_up_saved_covers(session: Session) -> list[SavedCover]:
    """0.8.65 verification: the owed covers a start-up catch-up may write: only those an
    Apply's confirmation listed (sealed) and that were then held or failed. 0.8.65 second
    verification: and only with the file as that Apply left it on record (``sealed_file``,
    from its journal), which the write compares the file with (``require_as_applied``)."""

    return [
        saved
        for saved in owed_saved_covers(session)
        if saved.sealed and saved.sealed_file is not None
    ]


@read_slot()
def require_as_applied(saved: SavedCover) -> SourceIdentity:
    """Refuse a saved cover whose file is gone, or is no longer the file its Apply left (its
    size or time differs from the Library's record, which the Apply's write set). It fails
    alone and its cover stays saved: once the file is scanned again, its cover waits for Write
    them now or the next Apply. Returns the file's exact identity as checked (0.8.65
    verification: the write takes it).

    A sealed cover (0.8.65 second verification, and the trial merge's confirmed cover): the
    file must be byte for byte the one its Apply left (``SavedCover.sealed_file``, from that
    Apply's journal), whatever the Library's record says since; any other is
    ``NOT_AS_APPLIED``, and the seal is given up (``write_saved_covers``). Exact bytes, not the
    time, decide, as for an Undo: a network share may set a file's time again after a write."""

    sealed_file = saved.sealed_file
    try:
        stat = saved.path.stat()
    except OSError as exc:
        raise ArtworkMutationError(GONE) from exc
    if sealed_file is not None:
        if stat.st_size != sealed_file.size_bytes:
            raise ArtworkMutationError(NOT_AS_APPLIED)
    elif saved.size_bytes is not None and (stat.st_size, stat.st_mtime_ns) != (
        saved.size_bytes,
        saved.modified_time_ns,
    ):
        raise ArtworkMutationError(CHANGED)
    digest = hashlib.sha256()
    try:
        with saved.path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        after = saved.path.stat()
    except OSError as exc:
        raise ArtworkMutationError(GONE) from exc
    if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        raise ArtworkMutationError(CHANGED)
    if sealed_file is not None and digest.hexdigest() != sealed_file.sha256_hex:
        raise ArtworkMutationError(NOT_AS_APPLIED)
    return SourceIdentity(
        path=saved.path,
        size_bytes=int(stat.st_size),
        modified_time_ns=int(stat.st_mtime_ns),
        sha256_hex=digest.hexdigest(),
    )


def lost_cover_write(
    session_factory: sessionmaker[Session], saved: SavedCover
) -> ArtworkMutationReceipt | None:
    """The write that already put this saved cover in its file, when the record that it did was
    lost (the app stopped right after the write, or the database was busy). Found in the
    journal: a cover write of this proposal's picture to this track, made after its Apply and
    after the cover was saved, that no Undo took back. None: the cover still waits.

    The file must still be what that write left (``_holds_cover_of``). Reads the file only when
    such a write is on record."""

    if saved.apply_operation_id is None:
        return None
    events = ArtworkTransactionEventStore(session_factory).standing_applies_of(saved.candidate_id)
    if not events:
        return None
    applied = FileTransactionEventStore(session_factory).load_transaction(saved.apply_operation_id)
    if not applied:
        return None
    since = applied[-1].occurred_at
    if saved.saved_at is not None:
        since = max(since, saved.saved_at)
    wanted = saved.provenance()
    for event in events:
        try:
            receipt = receipt_from_committed_event(event, verify_current_files=False)
        except ArtworkMutationError:
            continue
        written = receipt.provenance
        if receipt.committed_at < since or (
            written.provider_key,
            written.candidate_id,
            written.context_id,
            written.expected_url,
        ) != (
            wanted.provider_key,
            wanted.candidate_id,
            wanted.context_id,
            wanted.expected_url,
        ):
            continue
        with session_factory() as session:
            track = resolve_inventory_path(session, receipt.source_path)
        if (
            track is not None
            and track.inventory_record_id == saved.inventory_record_id
            and _holds_cover_of(saved, receipt)
        ):
            return receipt
    return None


def _holds_cover_of(saved: SavedCover, receipt: ArtworkMutationReceipt) -> bool:
    """Whether the file is still exactly what that cover write left. For a person's Write them
    now (a cover that is not sealed), also when only the rest of the file changed since and its
    cover is still that picture, so it isn't written a second time."""

    try:
        actual = capture_source_identity(saved.path)
        if (actual.size_bytes, actual.sha256_hex) == (
            receipt.after.size_bytes,
            receipt.after.sha256,
        ):
            return True
        if saved.sealed_file is not None:
            return False
        picture = read_media_embedded_front_cover(saved.path)
    except Exception:  # an unreadable file: the write's own check says why
        return False
    return (
        picture is not None
        and hashlib.sha256(picture.data).hexdigest() == receipt.provenance.payload_sha256
    )


def cover_written_with(
    session: Session, apply_operation_id: str, path: Path
) -> tuple[Path, ReviewerDecision] | None:
    """The saved cover the Apply ``apply_operation_id`` embedded after its tags in the file now
    at ``path``, with that file's Library path: what that Apply's Undo puts back first."""

    inventory = _inventory(session, path)
    if inventory is None:
        return None
    cover = ReviewerDecisionRepository(session).track(int(inventory.id)).cover
    embedded = None if cover is None else cover.document.get(EMBEDDED_BY_KEY)
    if (
        cover is None
        or not isinstance(embedded, dict)
        or embedded.get("apply_operation_id") != apply_operation_id
        or not isinstance(embedded.get("operation_id"), str)
        or not isinstance(embedded.get("candidate_id"), str)
    ):
        return None
    return Path(inventory.path), cover


def require_writable(session_factory: sessionmaker[Session], saved: SavedCover) -> None:
    """Whether Write them now may take this cover: one already in its file is only settled; any
    other needs its file as the Apply left it (``require_as_applied``, which says why not)."""

    if lost_cover_write(session_factory, saved) is None:
        require_as_applied(saved)


def settle_lost_records(
    session_factory: sessionmaker[Session], paths: Sequence[Path] | None = None
) -> int:
    """Settle the covers already in their files whose record was lost (``lost_cover_write``):
    those of ``paths`` (an Undo's files), or at a start every cover only a person may write. A
    sealed cover is settled by the catch-up itself, which then tells Plex. Writes no file.
    Returns how many were settled."""

    with session_factory() as session:
        owed = (
            [saved for saved in owed_saved_covers(session) if saved.sealed_file is None]
            if paths is None
            else covers_waiting_after_apply(session, paths)
        )
    settled = 0
    for saved in owed:
        receipt = lost_cover_write(session_factory, saved)
        if receipt is not None:
            settled += settle_written(
                session_factory,
                receipt,
                saved.sha256,
                path=saved.path,
                apply_operation_id=saved.apply_operation_id,
                decision_id=saved.decision_id,
            )
    return settled


def write_saved_covers(
    session_factory: sessionmaker[Session],
    waiting: Sequence[SavedCover],
    *,
    store: ReviewedCoverStore,
    prepare: PrepareCover,
    write_one: WriteCover,
    fatal: Callable[[Exception], bool] = lambda _exc: False,
    is_cancelled: Callable[[], bool] | None = None,
    started: Callable[[int, SavedCover], None] | None = None,
    policy: str = "propose",
) -> SavedCoverOutcome:
    """Write each saved cover in ``waiting``, one after the other (see the module). ``policy``:
    Settings' Cover field write policy, checked for each file before its backup."""

    outcome = SavedCoverOutcome()
    payloads: dict[str, ArtworkImageBytes | None] = {}
    for index, saved in enumerate(waiting):
        if is_cancelled is not None and is_cancelled():
            outcome.cancelled = True
            break
        if started is not None:
            started(index, saved)
        try:
            # A cover its own write already put in the file is settled from that write's receipt,
            # sealed or not, and never written a second time.
            embedded = lost_cover_write(session_factory, saved)
            if embedded is not None:
                with session_factory.begin() as session:
                    settled = settle_embedded(
                        session,
                        path=saved.path,
                        sha256=saved.sha256,
                        operation_id=embedded.operation_id,
                        apply_operation_id=saved.apply_operation_id,
                        decision_id=saved.decision_id,
                    )
                if not settled:
                    raise ArtworkMutationError(REPLACED)
                outcome.written.append((saved, embedded))
                continue
            if saved.sha256 not in payloads:
                payloads[saved.sha256] = stored_payload(store, saved)
            payload = payloads[saved.sha256]
            if payload is None:
                raise ArtworkMutationError(NOT_KEPT)
            artwork = prepare(payload, saved.path)
            provenance = replace(
                saved.provenance(), payload_sha256=hashlib.sha256(artwork.data).hexdigest()
            )
            # 0.8.65 trial merge (second verification): a sealed cover (the server's seal, or the
            # desktop's confirmation at that Apply's click) is written, on every route, only into
            # the file exactly as its Apply left it (``SavedCover.sealed_file``, from the journal).
            identity = require_as_applied(saved)
            refused = policy_refusal(policy, saved.path)
            if refused is not None:
                raise ArtworkMutationError(refused)
            with session_factory.begin() as session:
                # The saved cover read earlier must still be the track's (an approval since may
                # have replaced or withdrawn it): only the picture that was confirmed is written.
                current = saved_cover_for(session, saved.path, candidate_id=saved.candidate_id)
                if current is None or (current.decision_id, current.sha256) != (
                    saved.decision_id,
                    saved.sha256,
                ):
                    raise ArtworkMutationError(REPLACED)
                authorization = ArtworkAuthorizationRepository(session).authorize(
                    source=saved.path, candidate_id=saved.candidate_id
                )
                ArtworkExecutionSnapshotRepository(session).bind(
                    source=saved.path, provenance=provenance, authorization=authorization
                )
            receipt, pending = write_one(saved, artwork, provenance, authorization, identity)
        except Exception as exc:
            if fatal(exc):
                raise
            outcome.failed.append((saved, str(exc) or type(exc).__name__))
            if str(exc) == NOT_AS_APPLIED:
                _release_seal(session_factory, saved)
            continue
        outcome.written.append((saved, receipt))
        if pending:
            outcome.projection_pending.append(saved.path)
        settle_written(
            session_factory,
            receipt,
            saved.sha256,
            apply_operation_id=saved.apply_operation_id,
            decision_id=saved.decision_id,
        )
    return outcome


def _release_seal(session_factory: sessionmaker[Session], saved: SavedCover) -> None:
    """0.8.65 second verification: a sealed cover whose file is no longer exactly what its
    Apply left is no longer written unattended: the server's seal goes, and so does the
    desktop's confirmation at that Apply's click. Its cover stays saved and owed, for Write
    them now. A failure here changes no file (the next try refuses again)."""

    from beatneat.application.saved_cover_marks import release, unseal

    try:
        with session_factory.begin() as session:
            unseal(session, saved.candidate_id)
            if saved.apply_operation_id is not None:
                release(
                    session,
                    candidate_id=saved.candidate_id,
                    operation_id=saved.apply_operation_id,
                    decision_id=saved.decision_id,
                    backup_retained=saved.backup_promised,
                )
    except Exception:  # nosec B110 - see the docstring
        return


def settle_written(
    session_factory: sessionmaker[Session],
    receipt: ArtworkMutationReceipt,
    sha256: str,
    *,
    path: Path | None = None,
    apply_operation_id: str | None = None,
    decision_id: str | None = None,
) -> bool:
    """A cover write committed: the saved cover of its file, when it is that picture, no longer
    waits (``apply_operation_id``: the Apply it belonged to, whose Undo puts it back first;
    ``path``: the file's name now, when it was renamed since). A failure changes no file: it is
    logged, the cover still reads as waiting, and the next look settles it from the write's
    receipt (``lost_cover_write``). Returns whether it was settled."""

    try:
        with session_factory.begin() as session:
            return settle_embedded(
                session,
                path=receipt.source_path if path is None else path,
                sha256=sha256,
                operation_id=receipt.operation_id,
                apply_operation_id=apply_operation_id,
                decision_id=decision_id,
            )
    except Exception:  # the write stands
        _LOGGER.warning(
            "The cover write %s is done, but could not be recorded. The next look at the waiting "
            "covers records it.",
            receipt.operation_id,
            exc_info=True,
        )
        return False


__all__ = [
    "CHANGED",
    "GONE",
    "NOT_AS_APPLIED",
    "NOT_KEPT",
    "REPLACED",
    "WAITING_PREFIX",
    "PrepareCover",
    "SavedCoverOutcome",
    "WriteCover",
    "catch_up_saved_covers",
    "lost_cover_write",
    "owed_saved_covers",
    "policy_refusal",
    "require_as_applied",
    "require_writable",
    "settle_lost_records",
    "settle_written",
    "waiting_reason",
    "write_saved_covers",
]
