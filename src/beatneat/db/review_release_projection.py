"""A disposable projection of MusicBrainz recording documents for Review readers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Final

from beatneat.db.compressed_text import CompressedTextError, decode

if TYPE_CHECKING:
    from sqlalchemy import Connection

PROJECTION_RULES_VERSION: Final = 1
_RECORDINGS_PER_CHECK: Final = 2048
_FIELDS = (
    "title",
    "artist_credit",
    "artist_credit_names",
    "primary_type",
    "secondary_types",
)


def payload_digest(payload: str | bytes) -> bytes:
    stored = payload.encode("utf-8") if isinstance(payload, str) else payload
    return hashlib.sha256(stored).digest()


def recording_projection(payload: str | bytes, release_id: str) -> str | None:
    """Project the recording credits and the queue's fields of one exact release."""
    try:
        document = json.loads(decode(payload))
    except (CompressedTextError, TypeError, ValueError):
        return None
    if not isinstance(document, dict):
        return None
    releases = document.get("releases")
    if not isinstance(releases, list):
        return None
    entry = next(
        (
            item
            for item in releases
            if isinstance(item, dict)
            and isinstance(source_id := item.get("release_id"), str)
            and source_id.strip().lower() == release_id
        ),
        None,
    )
    if entry is None:
        return None
    identities = document.get("artist_identities")
    credited = (
        [
            {"credited_name": identity["credited_name"]}
            for identity in identities
            if isinstance(identity, dict) and isinstance(identity.get("credited_name"), str)
        ]
        if isinstance(identities, list)
        else []
    )
    return json.dumps(
        [
            {
                "artist_credit": document.get("artist_credit"),
                "artist_identities": credited,
            },
            {key: entry[key] for key in _FIELDS if key in entry},
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )


def register_projection_functions(connection: Any) -> None:
    connection.create_function(
        "mp3_cleaner_review_payload_digest", 1, payload_digest, deterministic=True
    )
    connection.create_function(
        "mp3_cleaner_review_release_projection", 2, recording_projection, deterministic=True
    )
    connection.create_function(
        "mp3_cleaner_review_projection_rules",
        0,
        lambda: PROJECTION_RULES_VERSION,
        deterministic=True,
    )


# What each current proposal's projection must hold, for the recordings passed as a JSON list.
_EXPECTED: Final = """
    WITH active_keys AS MATERIALIZED (
        SELECT DISTINCT active.provider_result_id, active.release_id
        FROM json_each(?) AS wanted
        CROSS JOIN review_current_release_evidence AS active
          ON active.provider_result_id = wanted.value
    ), expected AS MATERIALIZED (
        SELECT p.id AS provider_result_id, active.release_id,
               mp3_cleaner_review_projection_rules() AS rules_version,
               mp3_cleaner_review_payload_digest(p.payload) AS payload_digest,
               mp3_cleaner_review_release_projection(p.payload, active.release_id)
                   AS document
        FROM active_keys AS active
        CROSS JOIN provider_results AS p INDEXED BY sqlite_autoindex_provider_results_1
          ON p.id = active.provider_result_id
    )
"""
_DIFFERS: Final = """
    FROM expected
    LEFT JOIN review_release_projections AS cached
      ON cached.provider_result_id = expected.provider_result_id
     AND cached.release_id = expected.release_id
    WHERE cached.rules_version IS NOT expected.rules_version
       OR cached.payload_digest IS NOT expected.payload_digest
       OR cached.document IS NOT expected.document
"""
# Both statements are the constants above, joined: nothing a caller passes becomes SQL.
_FIND_DIFFERENCES: Final = f"""{_EXPECTED}
    SELECT DISTINCT expected.provider_result_id {_DIFFERS}"""  # nosec B608
_REPAIR_DIFFERENCES: Final = f"""
    INSERT INTO review_release_projections
        (provider_result_id, release_id, rules_version, payload_digest, document)
    {_EXPECTED}
    SELECT expected.* {_DIFFERS}
    ON CONFLICT (provider_result_id, release_id) DO UPDATE
    SET rules_version = excluded.rules_version,
        payload_digest = excluded.payload_digest,
        document = excluded.document
    RETURNING provider_result_id"""  # nosec B608


def release_projection_differences(
    connection: Connection, *, after: int = 0
) -> tuple[tuple[str, ...], int]:
    """The recordings of one bounded slice whose projections differ, and the next position.

    A read (0.8.65): the check looks here first, and takes the write lock only for what
    :func:`repair_release_projections` then has to change."""
    # Count historical and non-recording results against the limit too. Even a large gap
    # with no current candidates then costs at most one bounded walk of the table.
    rows = connection.exec_driver_sql(
        "SELECT rowid, id FROM provider_results WHERE rowid > ? ORDER BY rowid LIMIT ?",
        (after, _RECORDINGS_PER_CHECK + 1),
    ).all()
    batch = rows[:_RECORDINGS_PER_CHECK]
    if not batch:
        return (), 0
    differing = connection.exec_driver_sql(
        _FIND_DIFFERENCES, (json.dumps([row.id for row in batch]),)
    ).scalars()
    return tuple(map(str, differing)), batch[-1].rowid if len(rows) > len(batch) else 0


def repair_release_projections(connection: Connection, recordings: Sequence[str]) -> int:
    """Project these recordings again where they differ, returning how many rows changed.

    They are compared again in the same statement: what another writer settled since the read
    is left as it is."""
    return len(
        connection.exec_driver_sql(_REPAIR_DIFFERENCES, (json.dumps(list(recordings)),)).all()
    )
