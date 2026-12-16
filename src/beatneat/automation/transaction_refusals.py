"""Transaction errors as structured refusals on every transport (0.8.37, part LA).

A media write the transaction refused or rolled back is a domain outcome, not a server fault. Since
0.7.48 a metadata write's ``MetadataMutationError`` (and a batch's ``BulkMetadataMutationError``)
is a structured HTTP 409, but four other transaction services still reached an API client as an
unhandled 500 and an MCP client as an opaque "Error executing tool": a cover write
(``ArtworkMutationError``), a duplicate removal (``DuplicateRecycleError``), a lossless conversion
(``LosslessConversionError``) and a folder-art move or restore (``FolderArtError``). Each is now a
409 with its own ``error`` code, the message and the cause (``transaction_refusal_detail``); the
HTTP API (``automation/api``), the MCP tools (``automation/mcp_server``) and a failed operation
run (``automation/runs.error_document``) all answer it the same way. Example: an
``artwork.embed.execute`` whose file changed after its preview answers::

    409 {"detail": {"error": "artwork_write_failed",
                    "message": "Artwork mutation refuses a changed source.", "cause": null}}

The transports only translate; the refusal itself is the transaction service's.
"""

from __future__ import annotations

from typing import Any, Final

from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.duplicate_recycle import DuplicateRecycleError
from beatneat.application.folder_art import FolderArtError
from beatneat.application.lossless_conversion import LosslessConversionError
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.audio.tag_preservation import preservation_error_document

# The HTTP status of a refused or rolled-back transaction (a conflict with the current files).
TRANSACTION_REFUSAL_STATUS: Final = 409
# The four transaction errors without a handler before 0.8.37, and their codes.
TRANSACTION_ERROR_CODES: Final[dict[type[Exception], str]] = {
    ArtworkMutationError: "artwork_write_failed",
    DuplicateRecycleError: "duplicate_removal_refused",
    LosslessConversionError: "lossless_conversion_refused",
    FolderArtError: "folder_art_refused",
}
TRANSACTION_ERRORS: Final = tuple(TRANSACTION_ERROR_CODES)


def transaction_refusal_detail(exc: BaseException) -> dict[str, Any] | None:
    """The structured 409 body of a refused or rolled-back transaction, or None.

    Covers the four transaction errors above and the metadata writes
    (``media_write_error_detail``); any other exception is None (the caller keeps its own
    handling: a ``ValueError`` is a 400, anything else a crash).
    """

    media = media_write_error_detail(exc)
    if media is not None:
        return media
    for error_type, code in TRANSACTION_ERROR_CODES.items():
        if isinstance(exc, error_type):
            return {"error": code, "message": str(exc), "cause": _cause_message(exc)}
    return None


def media_write_error_detail(exc: BaseException) -> dict[str, Any] | None:
    """The structured 409 body of a media write the transaction refused or rolled back.

    ``MetadataMutationError`` (one file) and ``BulkMetadataMutationError`` (a batch) are domain
    outcomes: the transaction refused the write, restored it, or kept its completed writes.
    ``recovery_required`` indicates that a file or its inventory record still needs recovery;
    ``files_restored`` that every file the batch wrote was restored; ``cause`` is the per-file
    reason (the staging error, for example "not a verified MPEG Layer III stream").
    """

    preservation = preservation_error_document(exc)
    if isinstance(exc, BulkMetadataMutationError):
        detail: dict[str, Any] = {
            "error": "bulk_metadata_mutation_failed",
            "message": str(exc),
            "recovery_required": exc.compensated is False,
            "files_restored": exc.compensated is True,
            "failed_member_index": exc.failed_member_index,
            "operation_id": exc.operation_id,
            "cause": _cause_message(exc),
        }
        if exc.stopped is not None:
            detail["stopped"] = exc.stopped.document()
            detail["recovery_required"] = exc.stopped.set_aside.state != "unchanged"
    elif isinstance(exc, MetadataMutationError):
        detail = {
            "error": "metadata_mutation_failed",
            "message": str(exc),
            "cause": _cause_message(exc),
        }
    else:
        return None
    if preservation is not None:
        # 0.7.54: the write would have changed tag data it does not manage (fail closed).
        detail["preservation"] = preservation
    if isinstance(exc, WriteRefusedError):
        # 0.7.56: refused before it started, by the rehearsal of the write (nothing written).
        detail["error"] = "write_refused"
        detail["write_refusal"] = exc.document()
    if isinstance(exc, BulkMetadataMutationError) and exc.refused_member_indexes:
        # 0.7.60: refused before the batch started: a path a member's write would create is
        # too long (nothing was written).
        detail["refused_member_indexes"] = list(exc.refused_member_indexes)
    failure = getattr(exc, "detail", None)
    if isinstance(failure, dict):
        # 0.7.60: the failure's own detail (the step, errno, the system's message, which path).
        detail["failure"] = failure
    return detail


def _cause_message(exc: BaseException) -> str | None:
    cause = exc.__cause__
    return None if cause is None else (str(cause) or type(cause).__name__)


__all__ = [
    "TRANSACTION_ERRORS",
    "TRANSACTION_ERROR_CODES",
    "TRANSACTION_REFUSAL_STATUS",
    "media_write_error_detail",
    "transaction_refusal_detail",
]
