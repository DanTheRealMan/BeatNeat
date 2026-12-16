"""Compressed stored documents and fingerprints stored once (0.8.x, part Z).

Revision ID: 0091_compressed_documents
Revises: 0090_fingerprint_failures

The production database had grown past 21 GB, two thirds of it a few columns of JSON and
fingerprint text (``db/compressed_text``). This revision changes the schema only; the rows are
converted later, in short verified chunks, by ``maintenance.database.compress.execute``
(``application/database_compression``). Nothing here rewrites a row.

**The file and artwork transaction journals.** Their CHECK constraints test the payload's JSON
(``json_valid``, ``json_type``), which a compressed BLOB fails, and a NULL is the only value that
passes them, but ``payload_document`` was ``NOT NULL``. So:

* the column's ``NOT NULL`` is removed with SQLite's documented procedure for a change that leaves
  the file format alone (https://www.sqlite.org/lang_altertable.html, section 7): in this
  migration's transaction, read ``schema_version``, ``PRAGMA writable_schema=ON``, update the
  table's text in ``sqlite_master`` where it equals the text just read (exactly one row),
  ``schema_version`` + 1, ``writable_schema=OFF``. Only the nine characters ``" NOT NULL"`` of
  ``payload_document TEXT NOT NULL`` change; the CHECK text and every other column stay
  byte-identical. Before the transaction commits, ``PRAGMA table_info`` must show exactly that one
  change and ``PRAGMA integrity_check`` of the table must say ``ok``, or the migration aborts and
  rolls back. A connection in SQLite's defensive mode gets it switched off for the edit and back
  on at once (Python's ``getconfig``/``setconfig``; ``pysqlite3`` has neither and never enables
  it);
* a compressed payload goes into the new BLOB column ``payload_compressed`` and its
  ``payload_document`` is NULL, which the old CHECK passes unchanged. Exactly one of the two is
  set (trigger), and a compressed insert must pass the same JSON shape test on its decoded text
  (the trigger's test is the CHECK's own payload part, read from the table's text);
* the JSON expression indexes stay as they are (a converted row indexes NULL, no error). The
  lookup fields they index are copied into plain columns with plain indexes
  (``manifest_decision_id`` or ``review_decision_id``, ``before_size_bytes``,
  ``before_sha256``), filled at insert by the application and by the conversion; a lookup asks
  the column OR the old expression. A trigger keeps a compressed row's columns equal to its
  payload's fields;
* the triggers that read a payload read ``COALESCE(payload_document,
  mp3_cleaner_document(payload_compressed))`` (DROP and CREATE, a reversible text edit), and the
  append-only UPDATE guards allow exactly one change: a text payload moved into
  ``payload_compressed`` (or back), the decoded text byte-identical and every other column
  unchanged.

This migration adds no application function to any CHECK constraint or index, so ``PRAGMA
quick_check``, ``PRAGMA integrity_check``, ``VACUUM INTO`` and the sqlite3 command-line tool work
on the file with plain SQLite wherever they did before (a database created from scratch has one
older CHECK, the file journal's since 0020, that calls ``mp3_cleaner_file_payload_valid``); only
triggers (run by writes, never by those checks) call
``mp3_cleaner_document``, as the guards already call ``mp3_cleaner_file_payload_valid`` and its
siblings.

**The review and artwork execution snapshots** keep their compressed text in the same column
(their CHECKs test only ``length``): their insert guards read the decoded text, and their
immutability guards allow the same single encoding-only change.

**Fingerprints stored once.** ``inventory_records.fingerprint_shared`` (``NOT NULL DEFAULT 0``, no
rewrite): when 1, ``fingerprint`` is NULL and the fingerprint is the payload of the row's current
``fingerprints`` row. A write that stores the row's own fingerprint again, or clears its current
fingerprint row, clears the flag (``trg_inventory_fingerprint_shared_reset``), so a reader never
takes a fingerprint the row no longer means.

The downgrade decompresses every row and restores every shared fingerprint first, then the
original triggers (the inverse text edit), drops the added indexes and ``fingerprint_shared``, and
rebuilds each journal once with its byte-identical original table text (0.8.36, part LM: create,
copy with the payloads decoded, drop, rename, indexes and triggers again; 0.8.31 dropped the four
added columns one by one, a whole-table rewrite each).
"""

from __future__ import annotations

import logging
import re
import sqlite3 as _python_sqlite3
import time
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from typing import Any

from alembic import op
from sqlalchemy.engine import Connection

revision = "0091_compressed_documents"
down_revision = "0090_fingerprint_failures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOCUMENT_FUNCTION = "mp3_cleaner_document"
_MARKER = b"MCZ\x01"
_NOT_NULL_TEXT = "payload_document TEXT NOT NULL"
_NULLABLE_TEXT = "payload_document TEXT"

# The two CREATE TABLE texts of file_transaction_events known before 0091: a database the
# migrations of 0.7.x created long ago (production) and one the current chain creates from
# empty (its CHECK calls mp3_cleaner_file_payload_valid). Matched whole, character for character.

_FILE_EVENTS_OLDER_TEXT = (
    'CREATE TABLE "file_transaction_events" (\n\tsequence INTEGER NOT NULL, \n'
    "\toperation_id VARCHAR(32) NOT NULL, \n\tevent_index INTEGER NOT NULL, \n\t"
    "parent_operation_id VARCHAR(32), \n\ttransaction_kind VARCHAR(20) NOT NU"
    "LL, \n\tevent_type VARCHAR(32) NOT NULL, \n\tpayload_document TEXT NOT NUL"
    "L, \n\toccurred_at DATETIME NOT NULL, \n\tPRIMARY KEY (sequence), \n\tCONSTR"
    "AINT ck_file_transaction_events_v2_identity_shape CHECK (length(operat"
    "ion_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND (parent_opera"
    "tion_id IS NULL OR (length(parent_operation_id) = 32 AND parent_operat"
    "ion_id NOT GLOB '*[^0-9a-f]*')) AND transaction_kind IN ('file_apply',"
    "'file_undo') AND event_type IN ('INTENT_RECORDED','PREPARED','PROMOTIO"
    "N_INTENT','TARGET_PROMOTED','SOURCE_REMOVAL_INTENT','FILESYSTEM_COMMIT"
    "TED','PROJECTION_INTENT','PROJECTION_UPDATED','RECOVERY_INTENT','COMMI"
    "TTED','ABORTED','ROLLED_BACK','RECOVERED_COMMITTED','RECOVERED_NOT_PRO"
    "MOTED','RECOVERY_REQUIRED') AND event_index >= 1 AND length(payload_do"
    "cument) BETWEEN 2 AND 65536 AND json_valid(payload_document) AND json_"
    "type(payload_document) = 'object' AND COALESCE((json_type(payload_docu"
    "ment, '$.manifest_document') = 'text' AND json_valid(json_extract(payl"
    "oad_document, '$.manifest_document')) AND json_type(payload_document, "
    "'$.source') = 'text' AND length(json_extract(payload_document, '$.sour"
    "ce')) > 0 AND json_type(payload_document, '$.target') = 'text' AND len"
    "gth(json_extract(payload_document, '$.target')) > 0 AND json_type(payl"
    "oad_document, '$.backup') = 'text' AND length(json_extract(payload_doc"
    "ument, '$.backup')) > 0 AND json_type(payload_document, '$.staged') = "
    "'text' AND length(json_extract(payload_document, '$.staged')) > 0 AND "
    "json_type(payload_document, '$.before') = 'object' AND json_type(paylo"
    "ad_document, '$.before.path') = 'text' AND json_type(payload_document,"
    " '$.before.size_bytes') = 'integer' AND json_extract(payload_document,"
    " '$.before.size_bytes') >= 0 AND json_type(payload_document, '$.before"
    ".modified_time_ns') = 'integer' AND json_type(payload_document, '$.bef"
    "ore.sha256_hex') = 'text' AND length(json_extract(payload_document, '$"
    ".before.sha256_hex')) = 64 AND json_extract(payload_document, '$.befor"
    "e.sha256_hex') NOT GLOB '*[^0-9a-f]*' AND (json_type(payload_document,"
    " '$.after') IS NULL OR (json_type(payload_document, '$.after') = 'obje"
    "ct' AND json_type(payload_document, '$.after.path') = 'text' AND json_"
    "type(payload_document, '$.after.size_bytes') = 'integer' AND json_extr"
    "act(payload_document, '$.after.size_bytes') >= 0 AND json_type(payload"
    "_document, '$.after.modified_time_ns') = 'integer' AND json_type(paylo"
    "ad_document, '$.after.sha256_hex') = 'text' AND length(json_extract(pa"
    "yload_document, '$.after.sha256_hex')) = 64 AND json_extract(payload_d"
    "ocument, '$.after.sha256_hex') NOT GLOB '*[^0-9a-f]*')) AND (json_type"
    "(payload_document, '$.filesystem_committed_at') IS NULL OR json_type(p"
    "ayload_document, '$.filesystem_committed_at') = 'text')), 0)), \n\tCONST"
    "RAINT uq_file_transaction_events_v2_operation_index UNIQUE (operation_"
    "id, event_index)\n)"
)

_FILE_EVENTS_CURRENT_TEXT = (
    'CREATE TABLE "file_transaction_events" (\n\tsequence INTEGER NOT NULL, \n'
    "\toperation_id VARCHAR(32) NOT NULL, \n\tevent_index INTEGER NOT NULL, \n\t"
    "parent_operation_id VARCHAR(32), \n\ttransaction_kind VARCHAR(20) NOT NU"
    "LL, \n\tevent_type VARCHAR(32) NOT NULL, \n\tpayload_document TEXT NOT NUL"
    "L, \n\toccurred_at DATETIME NOT NULL, \n\tPRIMARY KEY (sequence), \n\tCONSTR"
    "AINT ck_file_transaction_events_v2_identity_shape CHECK (length(operat"
    "ion_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND (parent_opera"
    "tion_id IS NULL OR (length(parent_operation_id) = 32 AND parent_operat"
    "ion_id NOT GLOB '*[^0-9a-f]*')) AND transaction_kind IN ('file_apply',"
    "'file_undo') AND event_type IN ('INTENT_RECORDED','PREPARED','PROMOTIO"
    "N_INTENT','TARGET_PROMOTED','SOURCE_REMOVAL_INTENT','FILESYSTEM_COMMIT"
    "TED','PROJECTION_INTENT','PROJECTION_UPDATED','RECOVERY_INTENT','COMMI"
    "TTED','ABORTED','ROLLED_BACK','RECOVERED_COMMITTED','RECOVERED_NOT_PRO"
    "MOTED','RECOVERY_REQUIRED') AND event_index >= 1 AND length(payload_do"
    "cument) BETWEEN 2 AND 65536 AND json_valid(payload_document) AND json_"
    "type(payload_document) = 'object' AND COALESCE((json_type(payload_docu"
    "ment, '$.manifest_document') = 'text' AND json_valid(json_extract(payl"
    "oad_document, '$.manifest_document')) AND mp3_cleaner_file_payload_val"
    "id(payload_document, transaction_kind) = 1 AND json_type(payload_docum"
    "ent, '$.review_candidate_id') = 'text' AND length(json_extract(payload"
    "_document, '$.review_candidate_id')) BETWEEN 1 AND 200 AND json_type(p"
    "ayload_document, '$.apply_authorized') = 'true' AND json_type(payload_"
    "document, '$.source_removal_authorized') IN ('true','false') AND json_"
    "type(payload_document, '$.source') = 'text' AND length(json_extract(pa"
    "yload_document, '$.source')) > 0 AND json_type(payload_document, '$.ta"
    "rget') = 'text' AND length(json_extract(payload_document, '$.target'))"
    " > 0 AND json_type(payload_document, '$.backup') = 'text' AND length(j"
    "son_extract(payload_document, '$.backup')) > 0 AND json_type(payload_d"
    "ocument, '$.staged') = 'text' AND length(json_extract(payload_document"
    ", '$.staged')) > 0 AND json_type(payload_document, '$.before') = 'obje"
    "ct' AND json_type(payload_document, '$.before.path') = 'text' AND json"
    "_type(payload_document, '$.before.size_bytes') = 'integer' AND json_ex"
    "tract(payload_document, '$.before.size_bytes') >= 0 AND json_type(payl"
    "oad_document, '$.before.modified_time_ns') = 'integer' AND json_type(p"
    "ayload_document, '$.before.sha256_hex') = 'text' AND length(json_extra"
    "ct(payload_document, '$.before.sha256_hex')) = 64 AND json_extract(pay"
    "load_document, '$.before.sha256_hex') NOT GLOB '*[^0-9a-f]*' AND (json"
    "_type(payload_document, '$.after') IS NULL OR (json_type(payload_docum"
    "ent, '$.after') = 'object' AND json_type(payload_document, '$.after.pa"
    "th') = 'text' AND json_type(payload_document, '$.after.size_bytes') = "
    "'integer' AND json_extract(payload_document, '$.after.size_bytes') >= "
    "0 AND json_type(payload_document, '$.after.modified_time_ns') = 'integ"
    "er' AND json_type(payload_document, '$.after.sha256_hex') = 'text' AND"
    " length(json_extract(payload_document, '$.after.sha256_hex')) = 64 AND"
    " json_extract(payload_document, '$.after.sha256_hex') NOT GLOB '*[^0-9"
    "a-f]*')) AND (json_type(payload_document, '$.filesystem_committed_at')"
    " IS NULL OR json_type(payload_document, '$.filesystem_committed_at') ="
    " 'text')), 0)), \n\tCONSTRAINT uq_file_transaction_events_v2_operation_i"
    "ndex UNIQUE (operation_id, event_index)\n)"
)

# The one CREATE TABLE text of artwork_transaction_events known before 0091.

_ARTWORK_EVENTS_TEXT = (
    'CREATE TABLE "artwork_transaction_events" (\n\tsequence INTEGER NOT NULL'
    ", \n\toperation_id VARCHAR(32) NOT NULL, \n\tevent_index INTEGER NOT NULL,"
    " \n\tparent_operation_id VARCHAR(32), \n\ttransaction_kind VARCHAR(20) NOT"
    " NULL, \n\tevent_type VARCHAR(32) NOT NULL, \n\tpayload_document TEXT NOT "
    "NULL, \n\toccurred_at DATETIME NOT NULL, \n\tPRIMARY KEY (sequence), \n\tCON"
    "STRAINT uq_artwork_transaction_events_0031_operation_index UNIQUE (ope"
    "ration_id, event_index), \n\tCONSTRAINT ck_artwork_transaction_events_00"
    "31_identity_shape CHECK (length(operation_id) = 32 AND operation_id NO"
    "T GLOB '*[^0-9a-f]*' AND (parent_operation_id IS NULL OR (length(paren"
    "t_operation_id) = 32 AND parent_operation_id NOT GLOB '*[^0-9a-f]*')) "
    "AND transaction_kind IN ('artwork_apply','artwork_undo') AND event_typ"
    "e IN ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT','FILESYSTEM_COMM"
    "ITTED','PROJECTION_INTENT','PROJECTION_UPDATED','ROLLBACK_INTENT','CLE"
    "ANUP_INTENT','RECOVERY_CLEANUP_INTENT','COMMITTED','ABORTED','ROLLED_B"
    "ACK','RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED"
    "') AND event_index >= 1 AND length(payload_document) BETWEEN 2 AND 655"
    "36 AND COALESCE(((json_valid(payload_document) AND json_type(payload_d"
    "ocument) = 'object' AND json_type(payload_document, '$.schema_version'"
    ") = 'integer' AND json_extract(payload_document, '$.schema_version') ="
    " 1 AND json_type(payload_document, '$.source_path') = 'text' AND lengt"
    "h(json_extract(payload_document, '$.source_path')) > 0 AND json_type(p"
    "ayload_document, '$.backup_path') = 'text' AND length(json_extract(pay"
    "load_document, '$.backup_path')) > 0 AND json_type(payload_document, '"
    "$.staged_path') = 'text' AND length(json_extract(payload_document, '$."
    "staged_path')) > 0 AND json_type(payload_document, '$.before') = 'obje"
    "ct' AND json_type(payload_document, '$.before.size_bytes') = 'integer'"
    " AND json_extract(payload_document, '$.before.size_bytes') >= 0 AND js"
    "on_type(payload_document, '$.before.modified_time_ns') = 'integer' AND"
    " json_type(payload_document, '$.before.sha256') = 'text' AND length(js"
    "on_extract(payload_document, '$.before.sha256')) = 64 AND json_extract"
    "(payload_document, '$.before.sha256') NOT GLOB '*[^0-9a-f]*' AND json_"
    "type(payload_document, '$.before.device_id') = 'integer' AND json_type"
    "(payload_document, '$.before.file_id') = 'integer' AND (json_type(payl"
    "oad_document, '$.after') = 'null' OR (json_type(payload_document, '$.a"
    "fter') = 'object' AND json_type(payload_document, '$.after.size_bytes'"
    ") = 'integer' AND json_extract(payload_document, '$.after.size_bytes')"
    " >= 0 AND json_type(payload_document, '$.after.modified_time_ns') = 'i"
    "nteger' AND json_type(payload_document, '$.after.sha256') = 'text' AND"
    " length(json_extract(payload_document, '$.after.sha256')) = 64 AND jso"
    "n_extract(payload_document, '$.after.sha256') NOT GLOB '*[^0-9a-f]*' A"
    "ND json_type(payload_document, '$.after.device_id') = 'integer' AND js"
    "on_type(payload_document, '$.after.file_id') = 'integer')) AND (json_t"
    "ype(payload_document, '$.artwork_provenance') = 'null' OR (json_type(p"
    "ayload_document, '$.artwork_provenance') = 'object' AND json_type(payl"
    "oad_document, '$.artwork_provenance.provider_key') = 'text' AND json_t"
    "ype(payload_document, '$.artwork_provenance.provider_name') = 'text' A"
    "ND json_type(payload_document, '$.artwork_provenance.candidate_id') = "
    "'text' AND json_type(payload_document, '$.artwork_provenance.context_i"
    "d') = 'text' AND json_type(payload_document, '$.artwork_provenance.exp"
    "ected_url') = 'text' AND json_type(payload_document, '$.artwork_proven"
    "ance.final_url') = 'text' AND json_type(payload_document, '$.artwork_p"
    "rovenance.payload_sha256') = 'text' AND length(json_extract(payload_do"
    "cument, '$.artwork_provenance.payload_sha256')) = 64 AND json_extract("
    "payload_document, '$.artwork_provenance.payload_sha256') NOT GLOB '*[^"
    "0-9a-f]*'))) OR (json_valid(payload_document) AND json_type(payload_do"
    "cument) = 'object' AND json_type(payload_document, '$.schema_version')"
    " = 'integer' AND json_extract(payload_document, '$.schema_version') = "
    "2 AND json_type(payload_document, '$.source_path') = 'text' AND length"
    "(json_extract(payload_document, '$.source_path')) > 0 AND json_type(pa"
    "yload_document, '$.backup_path') = 'text' AND length(json_extract(payl"
    "oad_document, '$.backup_path')) > 0 AND json_type(payload_document, '$"
    ".staged_path') = 'text' AND length(json_extract(payload_document, '$.s"
    "taged_path')) > 0 AND json_type(payload_document, '$.before') = 'objec"
    "t' AND json_type(payload_document, '$.before.size_bytes') = 'integer' "
    "AND json_extract(payload_document, '$.before.size_bytes') >= 0 AND jso"
    "n_type(payload_document, '$.before.modified_time_ns') = 'integer' AND "
    "json_type(payload_document, '$.before.sha256') = 'text' AND length(jso"
    "n_extract(payload_document, '$.before.sha256')) = 64 AND json_extract("
    "payload_document, '$.before.sha256') NOT GLOB '*[^0-9a-f]*' AND json_t"
    "ype(payload_document, '$.before.device_id') = 'integer' AND json_type("
    "payload_document, '$.before.file_id') = 'integer' AND (json_type(paylo"
    "ad_document, '$.after') = 'null' OR (json_type(payload_document, '$.af"
    "ter') = 'object' AND json_type(payload_document, '$.after.size_bytes')"
    " = 'integer' AND json_extract(payload_document, '$.after.size_bytes') "
    ">= 0 AND json_type(payload_document, '$.after.modified_time_ns') = 'in"
    "teger' AND json_type(payload_document, '$.after.sha256') = 'text' AND "
    "length(json_extract(payload_document, '$.after.sha256')) = 64 AND json"
    "_extract(payload_document, '$.after.sha256') NOT GLOB '*[^0-9a-f]*' AN"
    "D json_type(payload_document, '$.after.device_id') = 'integer' AND jso"
    "n_type(payload_document, '$.after.file_id') = 'integer')) AND json_typ"
    "e(payload_document, '$.artwork_provenance') = 'object' AND json_type(p"
    "ayload_document, '$.artwork_provenance.provider_key') = 'text' AND jso"
    "n_type(payload_document, '$.artwork_provenance.provider_name') = 'text"
    "' AND json_type(payload_document, '$.artwork_provenance.candidate_id')"
    " = 'text' AND json_type(payload_document, '$.artwork_provenance.contex"
    "t_id') = 'text' AND json_type(payload_document, '$.artwork_provenance."
    "expected_url') = 'text' AND json_type(payload_document, '$.artwork_pro"
    "venance.final_url') = 'text' AND json_type(payload_document, '$.artwor"
    "k_provenance.payload_sha256') = 'text' AND length(json_extract(payload"
    "_document, '$.artwork_provenance.payload_sha256')) = 64 AND json_extra"
    "ct(payload_document, '$.artwork_provenance.payload_sha256') NOT GLOB '"
    "*[^0-9a-f]*' AND json_type(payload_document, '$.review_decision_id') ="
    " 'text' AND length(json_extract(payload_document, '$.review_decision_i"
    "d')) = 36 AND json_type(payload_document, '$.review_candidate_id') = '"
    "text' AND length(json_extract(payload_document, '$.review_candidate_id"
    "')) BETWEEN 1 AND 200 AND json_extract(payload_document, '$.review_can"
    "didate_id') = json_extract(payload_document, '$.artwork_provenance.con"
    "text_id') AND json_type(payload_document, '$.apply_authorized') = 'tru"
    "e')), 0))\n)"
)

# Each journal's known texts before 0091 (any other text aborts the migration unchanged).
_ORIGINAL_TEXTS: dict[str, tuple[str, ...]] = {
    "file_transaction_events": (_FILE_EVENTS_OLDER_TEXT, _FILE_EVENTS_CURRENT_TEXT),
    "artwork_transaction_events": (_ARTWORK_EVENTS_TEXT,),
}
# The CHECK's payload part starts with this test; 0091 wraps the part in the two texts below.
_PAYLOAD_TEST = "length(payload_document) BETWEEN 2 AND 65536"
_NULL_OPEN = "(payload_document IS NULL OR ("
_NULL_CLOSE = "))"

# (table, CHECK constraint whose payload part the compressed-shape trigger repeats, lookup
# columns with the json_extract of the decoded payload each equals).
_JOURNALS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    (
        "file_transaction_events",
        "ck_file_transaction_events_v2_identity_shape",
        (
            (
                "manifest_decision_id",
                "json_extract(json_extract({d}, '$.manifest_document'), '$.decision_id')",
            ),
            ("before_size_bytes", "json_extract({d}, '$.before.size_bytes')"),
            ("before_sha256", "json_extract({d}, '$.before.sha256_hex')"),
        ),
    ),
    (
        "artwork_transaction_events",
        "ck_artwork_transaction_events_0031_identity_shape",
        (
            ("review_decision_id", "json_extract({d}, '$.review_decision_id')"),
            ("before_size_bytes", "json_extract({d}, '$.before.size_bytes')"),
            ("before_sha256", "json_extract({d}, '$.before.sha256')"),
        ),
    ),
)
_LOOKUP_TYPES = {
    "manifest_decision_id": "TEXT",
    "review_decision_id": "TEXT",
    "before_size_bytes": "INTEGER",
    "before_sha256": "TEXT",
}
_JOURNAL_BASE_COLUMNS = (
    "sequence",
    "operation_id",
    "event_index",
    "parent_operation_id",
    "transaction_kind",
    "event_type",
    "occurred_at",
)
_JOURNAL_MESSAGES = {
    "file_transaction_events": (
        "file transaction events are append-only",
        "file transaction payload must be stored exactly once",
        "compressed file transaction payload has an invalid shape",
        "file transaction lookup columns do not match the payload",
    ),
    "artwork_transaction_events": (
        "artwork transaction events are immutable",
        "artwork transaction payload must be stored exactly once",
        "compressed artwork transaction payload has an invalid shape",
        "artwork transaction lookup columns do not match the payload",
    ),
}

# Triggers whose payload reads become COALESCE(<alias>.payload_document,
# mp3_cleaner_document(<alias>.payload_compressed)); for the starred ones also the snapshot
# column they compare with.
_JOURNAL_READERS = (
    "file_transaction_events_insert_guard",
    "file_transaction_events_review_cleared_guard",
    "file_transaction_events_review_date_guard",
    "file_transaction_events_review_supplemental_guard",
    "file_undo_parent_payload_guard",
    "trg_file_event_execution_snapshot_insert",
    "artwork_event_execution_snapshot_guard",
    "artwork_event_provider_policy_guard",
    "artwork_transaction_event_insert_guard",
)
# Triggers whose snapshot reads become mp3_cleaner_document(<alias>.<column>).
_SNAPSHOT_COLUMNS = {
    "trg_file_event_execution_snapshot_insert": "manifest_document",
    "artwork_event_execution_snapshot_guard": "snapshot_document",
    "trg_review_execution_snapshot_insert": "manifest_document",
    "artwork_execution_snapshot_insert_guard": "snapshot_document",
}
# The append-only guards that gain the single encoding-only change, with its condition.
_SNAPSHOT_GUARDS = {
    "trg_review_execution_snapshot_update": (
        "review_execution_snapshots",
        "manifest_document",
        (
            "manifest_id",
            "decision_id",
            "candidate_id",
            "source_path",
            "apply_authorized",
            "source_removal_authorized",
            "created_at",
        ),
    ),
    "artwork_execution_snapshot_update_guard": (
        "artwork_execution_snapshots",
        "snapshot_document",
        ("decision_id", "candidate_id", "source_path", "apply_authorized", "created_at"),
    ),
}
_JOURNAL_GUARDS = {
    "file_transaction_events_update_guard": "file_transaction_events",
    "artwork_transaction_event_update_guard": "artwork_transaction_events",
}

_NEW_INDEXES = (
    "CREATE INDEX ix_file_event_apply_decision_id ON file_transaction_events "
    "(manifest_decision_id) WHERE transaction_kind = 'file_apply'",
    "CREATE INDEX ix_file_event_committed_apply_before ON file_transaction_events "
    "(before_size_bytes, before_sha256) "
    "WHERE transaction_kind = 'file_apply' AND event_type = 'COMMITTED'",
    "CREATE INDEX ix_artwork_event_committed_apply_before ON artwork_transaction_events "
    "(before_size_bytes, before_sha256) "
    "WHERE transaction_kind = 'artwork_apply' AND event_type = 'COMMITTED'",
    "CREATE UNIQUE INDEX uq_artwork_apply_review_decision_id ON artwork_transaction_events "
    "(review_decision_id) WHERE transaction_kind = 'artwork_apply' AND event_index = 1",
)
_NEW_INDEX_NAMES = (
    "ix_file_event_apply_decision_id",
    "ix_file_event_committed_apply_before",
    "ix_artwork_event_committed_apply_before",
    "uq_artwork_apply_review_decision_id",
)

_FILE_DECISION = (
    "json_extract(json_extract(COALESCE(NEW.payload_document, "
    "mp3_cleaner_document(NEW.payload_compressed)), '$.manifest_document'), '$.decision_id')"
)
_FILE_LIVE_DECISION = f"""
CREATE TRIGGER trg_file_apply_single_live_decision_stored
        BEFORE INSERT ON file_transaction_events
        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1
         AND json_valid(COALESCE(NEW.payload_document,
                                 mp3_cleaner_document(NEW.payload_compressed)))
        BEGIN
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM file_transaction_events AS prior
                WHERE prior.transaction_kind = 'file_apply'
                  AND prior.operation_id != NEW.operation_id
                  AND prior.manifest_decision_id = {_FILE_DECISION}
                  AND prior.event_index = (
                      SELECT MAX(latest.event_index) FROM file_transaction_events AS latest
                      WHERE latest.operation_id = prior.operation_id
                  )
                  AND prior.event_type NOT IN ('ABORTED', 'ROLLED_BACK', 'RECOVERED_NOT_PROMOTED')
            ) OR EXISTS (
                SELECT 1 FROM file_transaction_events AS prior
                WHERE prior.transaction_kind = 'file_apply'
                  AND prior.operation_id != NEW.operation_id
                  AND json_extract(
                      json_extract(prior.payload_document, '$.manifest_document'),
                      '$.decision_id'
                  ) = {_FILE_DECISION}
                  AND prior.event_index = (
                      SELECT MAX(latest.event_index) FROM file_transaction_events AS latest
                      WHERE latest.operation_id = prior.operation_id
                  )
                  AND prior.event_type NOT IN ('ABORTED', 'ROLLED_BACK', 'RECOVERED_NOT_PROMOTED')
            ) THEN RAISE(ABORT, 'Review decision already has a live or committed file Apply') END;
        END"""  # nosec B608 # fixed table and column names
_ARTWORK_DECISION = (
    "json_extract(COALESCE(NEW.payload_document, "
    "mp3_cleaner_document(NEW.payload_compressed)), '$.review_decision_id')"
)
_ARTWORK_UNIQUE_DECISION = f"""
CREATE TRIGGER trg_artwork_apply_unique_decision_stored
        BEFORE INSERT ON artwork_transaction_events
        WHEN NEW.transaction_kind = 'artwork_apply' AND NEW.event_index = 1
         AND json_valid(COALESCE(NEW.payload_document,
                                 mp3_cleaner_document(NEW.payload_compressed)))
        BEGIN
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM artwork_transaction_events AS prior
                WHERE prior.transaction_kind = 'artwork_apply' AND prior.event_index = 1
                  AND prior.review_decision_id = {_ARTWORK_DECISION}
            ) OR EXISTS (
                SELECT 1 FROM artwork_transaction_events AS prior
                WHERE prior.transaction_kind = 'artwork_apply' AND prior.event_index = 1
                  AND json_extract(prior.payload_document, '$.review_decision_id')
                      = {_ARTWORK_DECISION}
            ) THEN RAISE(ABORT, 'artwork Review decision already has an Apply') END;
        END"""  # nosec B608 # fixed table and column names
_FINGERPRINT_SHARED_RESET = """
CREATE TRIGGER trg_inventory_fingerprint_shared_reset
        AFTER UPDATE OF fingerprint, current_fingerprint_id ON inventory_records
        FOR EACH ROW
        WHEN OLD.fingerprint_shared = 1 AND NEW.fingerprint_shared = 1
         AND (NEW.fingerprint IS NOT NULL OR NEW.current_fingerprint_id IS NULL)
        BEGIN
            UPDATE inventory_records SET fingerprint_shared = 0 WHERE id = NEW.id;
        END"""
_NEW_TRIGGER_NAMES = (
    "trg_file_event_stored_payload",
    "trg_artwork_event_stored_payload",
    "trg_file_apply_single_live_decision_stored",
    "trg_artwork_apply_unique_decision_stored",
    "trg_inventory_fingerprint_shared_reset",
)


class CompressedDocumentsMigrationError(RuntimeError):
    """The schema edit did not verify; the migration's transaction is rolled back."""


# ---- text edits -----------------------------------------------------------------------------


def _document(alias: str) -> str:
    return f"COALESCE({alias}.payload_document, {_DOCUMENT_FUNCTION}({alias}.payload_compressed))"


_PAYLOAD_READ = re.compile(r"\b([A-Za-z_][A-Za-z_0-9]*)\.payload_document\b")
_PAYLOAD_DECODED = re.compile(
    r"COALESCE\(([A-Za-z_][A-Za-z_0-9]*)\.payload_document, "
    + _DOCUMENT_FUNCTION
    + r"\(\1\.payload_compressed\)\)"
)


def _decode_journal_reads(sql: str) -> str:
    if _DOCUMENT_FUNCTION + "(" in sql and "payload_compressed" in sql:
        raise CompressedDocumentsMigrationError("A journal trigger already reads compressed text.")
    return _PAYLOAD_READ.sub(lambda match: _document(match.group(1)), sql)


def _encode_journal_reads(sql: str) -> str:
    return _PAYLOAD_DECODED.sub(lambda match: f"{match.group(1)}.payload_document", sql)


def _decode_snapshot_reads(sql: str, column: str) -> str:
    pattern = re.compile(r"\b([A-Za-z_][A-Za-z_0-9]*)\." + column + r"\b")
    return pattern.sub(lambda match: f"{_DOCUMENT_FUNCTION}({match.group(0)})", sql)


def _encode_snapshot_reads(sql: str, column: str) -> str:
    pattern = re.compile(_DOCUMENT_FUNCTION + r"\(([A-Za-z_][A-Za-z_0-9]*\." + column + r")\)")
    return pattern.sub(lambda match: match.group(1), sql)


def _guard_condition(name: str) -> str:
    """The single change an append-only guard allows (see the module)."""

    if name in _JOURNAL_GUARDS:
        table = _JOURNAL_GUARDS[name]
        lookups = next(columns for journal, _check, columns in _JOURNALS if journal == table)
        same = " AND ".join(f"NEW.{column} IS OLD.{column}" for column in _JOURNAL_BASE_COLUMNS)
        decoded = _document("NEW")
        fields = " AND ".join(
            f"NEW.{column} IS {expression.format(d=decoded)}" for column, expression in lookups
        )
        return (
            f"{same} AND ((OLD.payload_document IS NOT NULL AND OLD.payload_compressed IS NULL "
            "AND NEW.payload_document IS NULL AND NEW.payload_compressed IS NOT NULL "
            f"AND {_DOCUMENT_FUNCTION}(NEW.payload_compressed) IS OLD.payload_document) "
            "OR (OLD.payload_document IS NULL AND OLD.payload_compressed IS NOT NULL "
            "AND NEW.payload_compressed IS NULL "
            f"AND NEW.payload_document IS {_DOCUMENT_FUNCTION}(OLD.payload_compressed))) "
            f"AND {fields}"
        )
    _table, column, others = _SNAPSHOT_GUARDS[name]
    same = " AND ".join(f"NEW.{other} IS OLD.{other}" for other in others)
    return (
        f"{same} AND typeof(NEW.{column}) IS NOT typeof(OLD.{column}) "
        f"AND {_DOCUMENT_FUNCTION}(NEW.{column}) IS {_DOCUMENT_FUNCTION}(OLD.{column})"
    )


def _guard_clause(name: str) -> str:
    return f"WHEN NOT ({_guard_condition(name)})\n        "


def _allow_encoding_change(sql: str, name: str) -> str:
    position = sql.find("BEGIN")
    if position < 0 or " WHEN " in sql[:position]:
        raise CompressedDocumentsMigrationError(f"The guard {name} has an unexpected shape.")
    return sql[:position] + _guard_clause(name) + sql[position:]


def _forbid_encoding_change(sql: str, name: str) -> str:
    clause = _guard_clause(name)
    if sql.count(clause) != 1:
        raise CompressedDocumentsMigrationError(f"The guard {name} was changed after 0091.")
    return sql.replace(clause, "")


def _check_span(table_sql: str, constraint: str) -> tuple[int, int]:
    """Where the expression of a named CHECK constraint starts and ends in a table's text."""

    start = table_sql.find(f"CONSTRAINT {constraint} CHECK (")
    if start < 0 or table_sql.find(f"CONSTRAINT {constraint} CHECK (", start + 1) >= 0:
        raise CompressedDocumentsMigrationError(f"The constraint {constraint} was not found once.")
    position = table_sql.index("(", start + len(f"CONSTRAINT {constraint} CHECK"))
    depth = 0
    quoted = False
    for index in range(position, len(table_sql)):
        character = table_sql[index]
        if character == "'":
            quoted = not quoted
        elif not quoted and character == "(":
            depth += 1
        elif not quoted and character == ")":
            depth -= 1
            if depth == 0:
                return position + 1, index
    raise CompressedDocumentsMigrationError(f"The constraint {constraint} is not closed.")


def _check_expression(table_sql: str, constraint: str) -> str:
    """The expression of a named CHECK constraint in a CREATE TABLE text."""

    start, end = _check_span(table_sql, constraint)
    return table_sql[start:end]


def _outside_quotes(sql: str, replace: Callable[[str], str]) -> str:
    """``replace`` applied to the parts of ``sql`` outside its single-quoted literals."""

    parts = re.split(r"('(?:[^']|'')*')", sql)
    return "".join(part if index % 2 else replace(part) for index, part in enumerate(parts))


def _payload_shape(table_sql: str, constraint: str) -> str:
    """The payload part of a journal's CHECK, reading the decoded compressed payload.

    The part runs from the payload's length test to the end of the CHECK; a column of the row it
    names (a guard function's ``transaction_kind``) reads the inserted row's value."""

    expression = _check_expression(table_sql, constraint)
    start = expression.find("length(payload_document) BETWEEN 2 AND 65536")
    if start < 0:
        raise CompressedDocumentsMigrationError(f"{constraint} has an unexpected payload test.")
    columns = "|".join(_JOURNAL_BASE_COLUMNS)

    def read_new(part: str) -> str:
        part = re.sub(rf"(?<![.\w])({columns})\b", r"NEW.\1", part)
        return re.sub(
            r"(?<![.\w])payload_document\b", f"{_DOCUMENT_FUNCTION}(NEW.payload_compressed)", part
        )

    return _outside_quotes(expression[start:], read_new)


def _stored_payload_trigger(table: str, constraint: str, table_sql: str) -> str:
    lookups = next(columns for journal, _check, columns in _JOURNALS if journal == table)
    _guard, once, shape, fields = _JOURNAL_MESSAGES[table]
    decoded = _document("NEW")
    mismatched = " OR ".join(
        f"NEW.{column} IS NOT {expression.format(d=decoded)}" for column, expression in lookups
    )
    supplied = " OR ".join(f"NEW.{column} IS NOT NULL" for column, _expression in lookups)
    name = (
        "trg_file_event_stored_payload"
        if table == "file_transaction_events"
        else "trg_artwork_event_stored_payload"
    )
    return f"""
CREATE TRIGGER {name}
        BEFORE INSERT ON {table}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN (NEW.payload_document IS NULL) = (NEW.payload_compressed IS NULL)
                THEN RAISE(ABORT, '{once}') END;
            SELECT CASE WHEN NEW.payload_compressed IS NOT NULL
                AND NOT ({_payload_shape(table_sql, constraint)})
                THEN RAISE(ABORT, '{shape}') END;
            SELECT CASE WHEN (NEW.payload_compressed IS NOT NULL OR {supplied})
                AND (NOT json_valid({decoded}) OR {mismatched})
                THEN RAISE(ABORT, '{fields}') END;
        END"""


# ---- SQL helpers ----------------------------------------------------------------------------


def _scalar(bind: Connection, sql: str, *parameters: Any) -> Any:
    return bind.exec_driver_sql(sql, tuple(parameters)).scalar()


def _object_sql(bind: Connection, name: str) -> str:
    sql = _scalar(bind, "SELECT sql FROM sqlite_master WHERE name = ?", name)
    if not isinstance(sql, str):
        raise CompressedDocumentsMigrationError(f"The schema object {name} was not found.")
    return sql


def _recreate_trigger(bind: Connection, name: str, sql: str) -> None:
    bind.exec_driver_sql(f'DROP TRIGGER "{name}"')
    bind.exec_driver_sql(sql)


def _table_info(bind: Connection, table: str) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in bind.exec_driver_sql(f'PRAGMA table_info("{table}")').all()]


def _integrity_check(bind: Connection, table: str) -> None:
    """PRAGMA integrity_check of ``table`` (its rows, CHECKs and indexes); ``ok`` or abort.

    SQLite 3.33 and newer check one table when given its name; an older library would read the
    argument as a row limit, so it checks the whole database instead."""

    version = tuple(int(part) for part in str(_scalar(bind, "SELECT sqlite_version()")).split("."))
    sql = (
        f"PRAGMA integrity_check('{table}')" if version >= (3, 33, 0) else "PRAGMA integrity_check"
    )
    rows = [str(row[0]) for row in bind.exec_driver_sql(sql).all()]
    if rows != ["ok"]:
        raise CompressedDocumentsMigrationError(
            f"PRAGMA integrity_check of {table} after the schema edit did not say ok: "
            f"{'; '.join(rows[:5])}. The migration was rolled back."
        )


def _edit_table_text(
    bind: Connection,
    table: str,
    edit: Callable[[str], str],
    *,
    nullable_after: bool,
    check_integrity: bool = True,
) -> None:
    """Change ``table``'s CREATE text with SQLite's documented writable_schema procedure."""

    old = _object_sql(bind, table)
    new = edit(old)
    before = _table_info(bind, table)
    version = int(_scalar(bind, "PRAGMA schema_version"))
    # SQLite's defensive mode refuses writable_schema. Python's sqlite3 can read and set it
    # (getconfig/setconfig); pysqlite3 has neither and, like Python's, never enables it.
    dbapi = bind.connection.driver_connection
    get_config = getattr(dbapi, "getconfig", None)
    set_config = getattr(dbapi, "setconfig", None)
    defensive_flag = getattr(_python_sqlite3, "SQLITE_DBCONFIG_DEFENSIVE", None)
    defensive = (
        bool(get_config(defensive_flag))
        if callable(get_config) and defensive_flag is not None
        else False
    )
    try:
        if defensive and callable(set_config):
            set_config(defensive_flag, False)
        bind.exec_driver_sql("PRAGMA writable_schema=ON")
        try:
            changed = bind.exec_driver_sql(
                "UPDATE sqlite_master SET sql = ? WHERE type = 'table' AND name = ? AND sql = ?",
                (new, table, old),
            ).rowcount
            if changed != 1:
                raise CompressedDocumentsMigrationError(
                    f"The table text of {table} did not match exactly once ({changed})."
                )
            bind.exec_driver_sql(f"PRAGMA schema_version = {version + 1}")
        finally:
            bind.exec_driver_sql("PRAGMA writable_schema=OFF")
    finally:
        if defensive and callable(set_config):
            set_config(defensive_flag, True)
    after = _table_info(bind, table)
    expected = [
        (*row[:3], 0 if nullable_after else 1, *row[4:]) if row[1] == "payload_document" else row
        for row in before
    ]
    if after != expected or _object_sql(bind, table) != new:
        raise CompressedDocumentsMigrationError(
            f"The table {table} did not reload as expected after the schema edit; "
            "the migration was rolled back."
        )
    if check_integrity:
        _integrity_check(bind, table)


def _constraint_of(table: str) -> str:
    return next(constraint for journal, constraint, _lookups in _JOURNALS if journal == table)


def _relax(table: str, sql: str) -> str:
    """The journal's text with the payload column nullable and its CHECK's payload part
    allowing NULL: ``(payload_document IS NULL OR (<the part, character for character>))``."""

    if sql not in _ORIGINAL_TEXTS[table]:
        raise CompressedDocumentsMigrationError(
            f"The table {table} has a definition this version does not know, so its stored "
            "documents cannot be prepared for compression. Nothing was changed. Restore the "
            "database from a backup made by MP3 Cleaner, or report the problem."
        )
    relaxed = sql.replace(_NOT_NULL_TEXT, _NULLABLE_TEXT)
    start, end = _check_span(relaxed, _constraint_of(table))
    offset = relaxed.find(_PAYLOAD_TEST, start, end)
    if relaxed.count(_NOT_NULL_TEXT) or offset < 0 or relaxed.find(_PAYLOAD_TEST, offset + 1) >= 0:
        raise CompressedDocumentsMigrationError(
            f"The table {table} has an unexpected payload test."
        )
    return relaxed[:offset] + _NULL_OPEN + relaxed[offset:end] + _NULL_CLOSE + relaxed[end:]


def _restore(table: str, sql: str) -> str:
    """The exact original text of a journal that :func:`_relax` changed."""

    for original in _ORIGINAL_TEXTS[table]:
        if _relax(table, original) == sql:
            return original
    raise CompressedDocumentsMigrationError(
        f"The table {table} was changed after 0091; its original text cannot be restored."
    )


# ---- upgrade --------------------------------------------------------------------------------


def upgrade() -> None:
    bind = op.get_bind()
    # The schema edit comes first, so its statement opens the transaction every later step
    # joins: a failure anywhere rolls all of it back.
    # Both journals' texts are checked before anything is written.
    shapes = {table: _object_sql(bind, table) for table, _constraint, _lookups in _JOURNALS}
    for table, text in shapes.items():
        _relax(table, text)
    for table in shapes:
        _edit_table_text(bind, table, partial(_relax, table), nullable_after=True)
    for table, _constraint, lookups in _JOURNALS:
        bind.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN payload_compressed BLOB")
        for column, _expression in lookups:
            bind.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {_LOOKUP_TYPES[column]}")
    bind.exec_driver_sql(
        "ALTER TABLE inventory_records ADD COLUMN fingerprint_shared BOOLEAN NOT NULL DEFAULT 0"
    )
    for statement in _NEW_INDEXES:
        bind.exec_driver_sql(statement)
    for name in _JOURNAL_READERS:
        sql = _decode_journal_reads(_object_sql(bind, name))
        if name in _SNAPSHOT_COLUMNS:
            sql = _decode_snapshot_reads(sql, _SNAPSHOT_COLUMNS[name])
        _recreate_trigger(bind, name, sql)
    for name, column in _SNAPSHOT_COLUMNS.items():
        if name not in _JOURNAL_READERS:
            _recreate_trigger(bind, name, _decode_snapshot_reads(_object_sql(bind, name), column))
    for name in (*_JOURNAL_GUARDS, *_SNAPSHOT_GUARDS):
        _recreate_trigger(bind, name, _allow_encoding_change(_object_sql(bind, name), name))
    for table, constraint, _lookups in _JOURNALS:
        bind.exec_driver_sql(_stored_payload_trigger(table, constraint, shapes[table]).strip())
    bind.exec_driver_sql(_FILE_LIVE_DECISION.strip())
    bind.exec_driver_sql(_ARTWORK_UNIQUE_DECISION.strip())
    bind.exec_driver_sql(_FINGERPRINT_SHARED_RESET.strip())


# ---- downgrade ------------------------------------------------------------------------------


def _inflate(value: bytes) -> str:
    if value[:4] != _MARKER:
        raise CompressedDocumentsMigrationError("A stored BLOB is not a compressed document.")
    return zlib.decompress(value[4:]).decode("utf-8")


# 0.8.36 (part LM): the downgrade's own SQL function: a stored compressed document's text, or an
# error (the statement and the downgrade then roll back) for any BLOB that is not one.
_INFLATE_FUNCTION = "mp3_cleaner_0091_inflate"


def _sql_inflate(value: object) -> object:
    if isinstance(value, bytes):
        return _inflate(value)
    return value


def _register_inflate(bind: Connection) -> None:
    dbapi = bind.connection.driver_connection
    if dbapi is None:
        raise CompressedDocumentsMigrationError("The SQLite connection is not available.")
    dbapi.create_function(_INFLATE_FUNCTION, 1, _sql_inflate, deterministic=True)


_LOG = logging.getLogger("mp3_cleaner.db.migrations")


@contextmanager
def _timed(step: str) -> Iterator[None]:
    """Log how long a downgrade step took (0.8.36: what a large database spends its time on)."""

    started = time.monotonic()
    yield
    _LOG.info("Migration 0091 downgrade: %s took %.1f s", step, time.monotonic() - started)


# The tables whose compressed values go back to text in place (their columns stay).
_DECOMPRESSED_IN_PLACE = (
    ("provider_results", "payload"),
    ("provider_cache_entries", "payload"),
    ("fingerprints", "fingerprint_payload"),
    ("inventory_records", "fingerprint"),
    ("review_execution_snapshots", "manifest_document"),
    ("artwork_execution_snapshots", "snapshot_document"),
)


def _decompress_rows(bind: Connection) -> None:
    """Every compressed value outside the journals back to text, and every shared fingerprint
    back on its row (the journals' payloads go back as their tables are rebuilt).

    0.8.36 (part LM): one statement per table, decoding in the downgrade's SQL function (it
    refuses any BLOB that is not a compressed document), then a count proves no BLOB is left;
    0.8.31 updated each row with its own statement."""

    _register_inflate(bind)
    for table, column in _DECOMPRESSED_IN_PLACE:
        with _timed(f"{table}.{column} back to text"):
            bind.exec_driver_sql(
                f"UPDATE {table} SET {column} = {_INFLATE_FUNCTION}({column}) "  # nosec B608 # fixed table and column names
                f"WHERE typeof({column}) = 'blob'"
            )
        left = _scalar(bind, f"SELECT count(*) FROM {table} WHERE typeof({column}) = 'blob'")  # nosec B608 # fixed table and column names
        if left:
            raise CompressedDocumentsMigrationError(
                f"{left} compressed values of {table} could not be written back as text; "
                "nothing was changed."
            )
    with _timed("shared fingerprints back on their rows"):
        bind.exec_driver_sql(
            "UPDATE inventory_records SET fingerprint = (SELECT f.fingerprint_payload FROM "
            "fingerprints AS f WHERE f.id = inventory_records.current_fingerprint_id), "
            "fingerprint_shared = 0 WHERE fingerprint_shared = 1 AND fingerprint IS NULL "
            "AND EXISTS (SELECT 1 FROM fingerprints AS f WHERE f.id = "
            "inventory_records.current_fingerprint_id AND f.fingerprint_payload IS NOT NULL)"
        )
    left = _scalar(
        bind,
        "SELECT count(*) FROM inventory_records WHERE fingerprint_shared = 1 "
        "AND fingerprint IS NULL",
    )
    if left:
        raise CompressedDocumentsMigrationError(
            f"{left} shared fingerprints could not be put back on their rows; nothing was changed."
        )


def _without_added_columns(table: str, sql: str) -> str:
    """The journal's text with the columns 0091 added removed (SQLite's ADD COLUMN text)."""

    lookups = next(columns for journal, _check, columns in _JOURNALS if journal == table)
    text = sql
    for piece in ("payload_compressed BLOB", *(f"{c} {_LOOKUP_TYPES[c]}" for c, _e in lookups)):
        if text.count(", " + piece) != 1:
            raise CompressedDocumentsMigrationError(
                f"The table {table} was changed after 0091; its original text cannot be restored."
            )
        text = text.replace(", " + piece, "")
    return text


def _rebuild_journal(bind: Connection, table: str) -> None:
    """Give a journal back its pre-0091 table in one copy (0.8.36, part LM).

    SQLite's documented procedure for other changes (https://www.sqlite.org/lang_altertable.html,
    section 7): create the table under a new name with the original text, copy every row with
    its payload as text (decoded from ``payload_compressed`` where it is compressed), drop the
    old table, rename the new one, create the table's indexes and triggers again in their order.
    ``PRAGMA quick_check`` of the table then tests every copied row against the original CHECK
    and ``NOT NULL``, once (the copy itself runs with ``ignore_check_constraints``, so the CHECK's
    JSON tests are not evaluated twice); with the copy's row count, the exact original text and
    the indexes and triggers it is verified before the migration's transaction commits. The
    indexes are new, built by ``CREATE INDEX`` from the copied rows, so ``integrity_check``'s
    comparison of every index with the rows is left out: inside a transaction that has written a
    write-ahead log as large as the database, each of its page reads searches that log's index,
    and it took 468 s of a 1,188 s downgrade on production's copy. 0.8.31 dropped the four added
    columns one by one, and SQLite rewrites the whole table for each."""

    current = _object_sql(bind, table)
    original = _restore(table, _without_added_columns(table, current))
    prefix = f'CREATE TABLE "{table}" ('
    if not original.startswith(prefix):
        raise CompressedDocumentsMigrationError(f"The table {table} has an unexpected text.")
    indexes = [
        (str(name), str(sql))
        for name, sql in bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? "
            "AND sql IS NOT NULL ORDER BY rowid",
            (table,),
        ).all()
    ]
    triggers = [
        (str(name), str(sql))
        for name, sql in bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ? "
            "ORDER BY rowid",
            (table,),
        ).all()
    ]
    rows = int(_scalar(bind, f'SELECT count(*) FROM "{table}"'))  # nosec B608 # fixed table name
    rebuilt = f"_0091_downgrade_{table}"
    bind.exec_driver_sql(f'CREATE TABLE "{rebuilt}" (' + original[len(prefix) :])
    columns = ", ".join((*_JOURNAL_BASE_COLUMNS, "payload_document"))
    with _timed(f"{table}: the copy of {rows:,} rows"):
        bind.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
        try:
            bind.exec_driver_sql(
                f'INSERT INTO "{rebuilt}" ({columns}) SELECT {", ".join(_JOURNAL_BASE_COLUMNS)}, '  # nosec B608 # fixed table and column names
                "CASE WHEN payload_compressed IS NULL THEN payload_document "
                f'ELSE {_INFLATE_FUNCTION}(payload_compressed) END FROM "{table}" ORDER BY sequence'
            )
        finally:
            bind.exec_driver_sql("PRAGMA ignore_check_constraints = OFF")
    copied = int(_scalar(bind, f'SELECT count(*) FROM "{rebuilt}"'))  # nosec B608 # fixed table name
    if copied != rows:
        raise CompressedDocumentsMigrationError(
            f"The rebuilt {table} has {copied} rows, not {rows}; nothing was changed."
        )
    with _timed(f"{table}: drop, rename, indexes and triggers"):
        bind.exec_driver_sql(f'DROP TABLE "{table}"')
        bind.exec_driver_sql(f'ALTER TABLE "{rebuilt}" RENAME TO "{table}"')
        renamed = _object_sql(bind, table)
        if renamed != original:
            # SQLite writes the new name in its own form; the rest of the text is the original's.
            _replace_table_sql(bind, table, renamed, original)
        for _name, sql in (*indexes, *triggers):
            bind.exec_driver_sql(sql)
    for kind, expected in (("index", indexes), ("trigger", triggers)):
        found = [
            (str(name), str(sql))
            for name, sql in bind.exec_driver_sql(
                "SELECT name, sql FROM sqlite_master WHERE type = ? AND tbl_name = ? "
                "AND sql IS NOT NULL ORDER BY rowid",
                (kind, table),
            ).all()
        ]
        if found != expected:
            raise CompressedDocumentsMigrationError(
                f"The {kind}es of {table} did not come back as they were; nothing was changed."
            )
    if _object_sql(bind, table) != original:
        raise CompressedDocumentsMigrationError(f"{table} did not get its original text back.")
    with _timed(f"{table}: quick_check"):
        rows_checked = [
            str(row[0]) for row in bind.exec_driver_sql(f"PRAGMA quick_check('{table}')").all()
        ]
    if rows_checked != ["ok"]:
        raise CompressedDocumentsMigrationError(
            f"PRAGMA quick_check of {table} after its rebuild did not say ok: "
            f"{'; '.join(rows_checked[:5])}. The downgrade was rolled back."
        )


def _replace_table_sql(bind: Connection, table: str, old: str, new: str) -> None:
    """Swap a table's CREATE text for an equivalent one (the writable_schema procedure)."""

    if _object_sql(bind, table) != old:
        raise CompressedDocumentsMigrationError(f"The table {table} changed during the rebuild.")
    # The rebuilt table's payload column is NOT NULL again: its table_info stays as it is. Its
    # integrity is checked once, at the end of the rebuild.
    _edit_table_text(bind, table, lambda _sql: new, nullable_after=False, check_integrity=False)


def downgrade() -> None:
    bind = op.get_bind()
    # A write opens the migration's transaction first, so a failure rolls back every step (a
    # DROP TRIGGER outside a transaction would be committed at once).
    bind.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    _decompress_rows(bind)
    for name in _NEW_TRIGGER_NAMES:
        bind.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{name}"')
    for name in (*_JOURNAL_GUARDS, *_SNAPSHOT_GUARDS):
        _recreate_trigger(bind, name, _forbid_encoding_change(_object_sql(bind, name), name))
    for name, column in _SNAPSHOT_COLUMNS.items():
        if name not in _JOURNAL_READERS:
            _recreate_trigger(bind, name, _encode_snapshot_reads(_object_sql(bind, name), column))
    for name in _JOURNAL_READERS:
        sql = _object_sql(bind, name)
        if name in _SNAPSHOT_COLUMNS:
            sql = _encode_snapshot_reads(sql, _SNAPSHOT_COLUMNS[name])
        _recreate_trigger(bind, name, _encode_journal_reads(sql))
    for index in _NEW_INDEX_NAMES:
        bind.exec_driver_sql(f'DROP INDEX IF EXISTS "{index}"')
    # One removed column: SQLite's DROP COLUMN rewrites the table once, as a rebuild would.
    with _timed("inventory_records.fingerprint_shared dropped"):
        bind.exec_driver_sql("ALTER TABLE inventory_records DROP COLUMN fingerprint_shared")
    for table, _constraint, _lookups in _JOURNALS:
        _rebuild_journal(bind, table)
        if _object_sql(bind, table) not in _ORIGINAL_TEXTS[table]:
            raise CompressedDocumentsMigrationError(f"{table} did not get its original text back.")
