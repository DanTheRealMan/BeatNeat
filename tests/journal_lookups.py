"""The lookup columns of a raw journal insert, for tests that write events with SQL (0.8.36, JX).

Since migration 0096 every file and artwork event must carry the lookup columns its payload holds
(``trg_file_event_lookup_columns``, ``trg_artwork_event_lookup_columns``), as the application
writes them. A test that inserts an event directly, to prove that another guard refuses it, adds
these columns with the values below, computed from its payload parameter exactly as the triggers
read them, so the guard under test is the one that answers. A payload that is not valid JSON
(or, for a file event, whose manifest is not) gets NULL, which the triggers do not check: the
journal's own guards refuse such a payload.
"""

from __future__ import annotations

FILE_LOOKUP_COLUMNS = "manifest_decision_id, before_size_bytes, before_sha256"
ARTWORK_LOOKUP_COLUMNS = "review_decision_id, before_size_bytes, before_sha256"


def file_lookup_values(parameter: str = ":payload_document") -> str:
    """SQL for a file event's three lookup columns, read from the payload ``parameter``."""

    valid = f"json_valid({parameter})"
    manifest = f"json_extract({parameter}, '$.manifest_document')"
    return (
        f"CASE WHEN {valid} AND json_valid({manifest}) "
        f"THEN json_extract({manifest}, '$.decision_id') END, "
        f"CASE WHEN {valid} THEN json_extract({parameter}, '$.before.size_bytes') END, "
        f"CASE WHEN {valid} THEN json_extract({parameter}, '$.before.sha256_hex') END"
    )


def artwork_lookup_values(parameter: str = ":payload_document") -> str:
    """SQL for an artwork event's three lookup columns, read from the payload ``parameter``."""

    valid = f"json_valid({parameter})"
    return (
        f"CASE WHEN {valid} THEN json_extract({parameter}, '$.review_decision_id') END, "
        f"CASE WHEN {valid} THEN json_extract({parameter}, '$.before.size_bytes') END, "
        f"CASE WHEN {valid} THEN json_extract({parameter}, '$.before.sha256') END"
    )
