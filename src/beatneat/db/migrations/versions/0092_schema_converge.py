"""A database migrated from 0.6.x gets the schema a new database has (0.8.35, part QB).

Revision ID: 0092_schema_converge
Revises: 0091_compressed_documents

The production database was created at 0.6.x and migrated up to 0091. Compared with a database
the chain creates from empty (tables, columns, CHECK constraints, indexes, triggers, views and
foreign keys), six definitions differ; every column, index, view and foreign key is the same.
Earlier revisions were tightened after that database had run them, so it kept their first texts:

* ``file_transaction_events``: its CHECK lacks five payload conditions a new database has
  (``mp3_cleaner_file_payload_valid(payload_document, transaction_kind) = 1``, a Review
  candidate id of 1-200 characters, ``apply_authorized`` true and ``source_removal_authorized``
  true or false);
* ``trg_file_event_stored_payload`` (0091) repeats that CHECK's payload part for a compressed
  payload, so it lacks the same five;
* ``file_transaction_events_insert_guard`` lacks the payload's JSON test and a file Apply's
  durable Review authority (an approved decision with the manifest's title, artist and album);
* ``file_undo_parent_payload_guard`` compares the Undo's payload fields with its committed Apply
  in SQL; a new database calls ``mp3_cleaner_file_undo_parent_valid`` (the repository's check);
* ``scan_roots``: 0001 creates it only when it does not exist, and that database had it already,
  as SQLAlchemy wrote it (other spacing);
* ``review_decisions``: its four table constraints come in a set's order, in every database (a
  table rebuild of an earlier revision listed them so; two new databases differ too). They are
  put in name order everywhere.

Every row of the production database already meets the newer definitions (checked on a copy:
the 1,290,865 journal events against the newer CHECK, the 175,100 file Apply intents against the
Review authority, the 413 Undo intents against the parent check), so the converged guards refuse
nothing the application writes.

This revision gives each definition its new text, character for character, and changes no row:

* a table's text with SQLite's documented procedure for a change that leaves the file format
  alone (https://www.sqlite.org/lang_altertable.html, section 7), as 0091 did: in this
  migration's transaction, ``schema_version`` read, ``PRAGMA writable_schema=ON``, the table's
  text replaced where it equals the older text (exactly one row), ``schema_version`` + 1,
  ``writable_schema=OFF``. ``PRAGMA table_xinfo``, ``index_list`` and ``foreign_key_list`` must
  be unchanged; then ``PRAGMA quick_check`` of the journal proves the newer CHECK on every row
  (an older row that failed it would roll everything back) and ``PRAGMA integrity_check`` of
  ``review_decisions`` and ``scan_roots`` checks their unique indexes still belong to their
  constraints;
* the triggers: the journal's triggers from the first changed one on are dropped and created
  again in their order (each unchanged one with its own text), so they fire in the same order as
  in a new database.

No table is rebuilt: nothing grows with the rows but the checks, which read the journal and the
decisions once (production's copy, 11.45 GB: 18.4 s, of which 11.7 s the journal's and 6.7 s the
decisions'; the write-ahead log grows by about 80 KB). A rebuild of the journal would have copied
1.29 million events at the start. ``FOREIGN_KEY_CHECK_AFTER``: the start-up skips its
whole-database foreign-key check after this revision (``db/engine.py``; 46 s warm there).

Each definition is recognized whole: its new text (nothing to do) or the older text above
(``review_decisions``: any order of its constraints); any other text aborts the migration before
anything is written, except ``scan_roots``': a development database made before 0001 may have a
table of its own there (other columns or defaults), which is left as it is.

Left as they are (none is part of the schema): ``sqlite_stat1`` and ``sqlite_stat4`` (statistics
an ``ANALYZE`` left, which the query planner uses) and the order in which ``PRAGMA index_list``
lists a table's identical indexes (their creation order, which differs between two new databases
too).

Plain SQLite: as in every database created since 0020, the journal's CHECK calls
``mp3_cleaner_file_payload_valid``, so a connection without the application's functions cannot
run ``VACUUM INTO``, or ``PRAGMA quick_check`` and ``integrity_check`` on a read-write
connection; a read-only connection checks the file, and the application registers its functions
on every connection (backups, compaction, diagnostics).

Downgrade: nothing is put back. The converged definitions are exactly those revision 0091 creates
in a new database, so the database is a valid 0091 database; the older texts were the drift.
"""

from __future__ import annotations

import logging
import sqlite3 as _python_sqlite3
import time
from collections.abc import Sequence
from typing import Any

from alembic import op
from sqlalchemy.engine import Connection

_LOG = logging.getLogger("mp3_cleaner.db.migrations")

# This revision changes no row and no foreign key (each converged table's ``foreign_key_list`` is
# checked unchanged), so it needs no whole-database ``PRAGMA foreign_key_check`` after it: the
# start-up skips that check when every revision it applied says so (``db/engine.py``; 46 s warm,
# 2.4 min in a first run, on production's 11.45 GB).
FOREIGN_KEY_CHECK_AFTER = False

revision = "0092_schema_converge"
down_revision = "0091_compressed_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JOURNAL = "file_transaction_events"
_REVIEW_DECISIONS = "review_decisions"
# How SQLAlchemy's CREATE TABLE text separates a table's columns and constraints.
_ITEM_SEPARATOR = ", \n\t"

# Each definition's two known texts: the older one (a database created at 0.6.x and migrated to
# 0091) and the current one (the chain from empty to 0091). Matched whole, character for character.

_FILE_EVENTS_OLDER = (
    'CREATE TABLE "file_transaction_events" (\n\tsequence INTEGER NOT NULL, \n\toperati'
    "on_id VARCHAR(32) NOT NULL, \n\tevent_index INTEGER NOT NULL, \n\tparent_operation"
    "_id VARCHAR(32), \n\ttransaction_kind VARCHAR(20) NOT NULL, \n\tevent_type VARCHAR"
    "(32) NOT NULL, \n\tpayload_document TEXT, \n\toccurred_at DATETIME NOT NULL, paylo"
    "ad_compressed BLOB, manifest_decision_id TEXT, before_size_bytes INTEGER, before_s"
    "ha256 TEXT, \n\tPRIMARY KEY (sequence), \n\tCONSTRAINT ck_file_transaction_events_"
    "v2_identity_shape CHECK (length(operation_id) = 32 AND operation_id NOT GLOB '*[^0"
    "-9a-f]*' AND (parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND"
    " parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND transaction_kind IN ('file_apply"
    "','file_undo') AND event_type IN ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT',"
    "'TARGET_PROMOTED','SOURCE_REMOVAL_INTENT','FILESYSTEM_COMMITTED','PROJECTION_INTEN"
    "T','PROJECTION_UPDATED','RECOVERY_INTENT','COMMITTED','ABORTED','ROLLED_BACK','REC"
    "OVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED') AND event_index >="
    " 1 AND (payload_document IS NULL OR (length(payload_document) BETWEEN 2 AND 65536 "
    "AND json_valid(payload_document) AND json_type(payload_document) = 'object' AND CO"
    "ALESCE((json_type(payload_document, '$.manifest_document') = 'text' AND json_valid"
    "(json_extract(payload_document, '$.manifest_document')) AND json_type(payload_docu"
    "ment, '$.source') = 'text' AND length(json_extract(payload_document, '$.source')) "
    "> 0 AND json_type(payload_document, '$.target') = 'text' AND length(json_extract(p"
    "ayload_document, '$.target')) > 0 AND json_type(payload_document, '$.backup') = 't"
    "ext' AND length(json_extract(payload_document, '$.backup')) > 0 AND json_type(payl"
    "oad_document, '$.staged') = 'text' AND length(json_extract(payload_document, '$.st"
    "aged')) > 0 AND json_type(payload_document, '$.before') = 'object' AND json_type(p"
    "ayload_document, '$.before.path') = 'text' AND json_type(payload_document, '$.befo"
    "re.size_bytes') = 'integer' AND json_extract(payload_document, '$.before.size_byte"
    "s') >= 0 AND json_type(payload_document, '$.before.modified_time_ns') = 'integer' "
    "AND json_type(payload_document, '$.before.sha256_hex') = 'text' AND length(json_ex"
    "tract(payload_document, '$.before.sha256_hex')) = 64 AND json_extract(payload_docu"
    "ment, '$.before.sha256_hex') NOT GLOB '*[^0-9a-f]*' AND (json_type(payload_documen"
    "t, '$.after') IS NULL OR (json_type(payload_document, '$.after') = 'object' AND js"
    "on_type(payload_document, '$.after.path') = 'text' AND json_type(payload_document,"
    " '$.after.size_bytes') = 'integer' AND json_extract(payload_document, '$.after.siz"
    "e_bytes') >= 0 AND json_type(payload_document, '$.after.modified_time_ns') = 'inte"
    "ger' AND json_type(payload_document, '$.after.sha256_hex') = 'text' AND length(jso"
    "n_extract(payload_document, '$.after.sha256_hex')) = 64 AND json_extract(payload_d"
    "ocument, '$.after.sha256_hex') NOT GLOB '*[^0-9a-f]*')) AND (json_type(payload_doc"
    "ument, '$.filesystem_committed_at') IS NULL OR json_type(payload_document, '$.file"
    "system_committed_at') = 'text')), 0)))), \n\tCONSTRAINT uq_file_transaction_events"
    "_v2_operation_index UNIQUE (operation_id, event_index)\n)"
)

_FILE_EVENTS_CURRENT = (
    'CREATE TABLE "file_transaction_events" (\n\tsequence INTEGER NOT NULL, \n\toperati'
    "on_id VARCHAR(32) NOT NULL, \n\tevent_index INTEGER NOT NULL, \n\tparent_operation"
    "_id VARCHAR(32), \n\ttransaction_kind VARCHAR(20) NOT NULL, \n\tevent_type VARCHAR"
    "(32) NOT NULL, \n\tpayload_document TEXT, \n\toccurred_at DATETIME NOT NULL, paylo"
    "ad_compressed BLOB, manifest_decision_id TEXT, before_size_bytes INTEGER, before_s"
    "ha256 TEXT, \n\tPRIMARY KEY (sequence), \n\tCONSTRAINT ck_file_transaction_events_"
    "v2_identity_shape CHECK (length(operation_id) = 32 AND operation_id NOT GLOB '*[^0"
    "-9a-f]*' AND (parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND"
    " parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND transaction_kind IN ('file_apply"
    "','file_undo') AND event_type IN ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT',"
    "'TARGET_PROMOTED','SOURCE_REMOVAL_INTENT','FILESYSTEM_COMMITTED','PROJECTION_INTEN"
    "T','PROJECTION_UPDATED','RECOVERY_INTENT','COMMITTED','ABORTED','ROLLED_BACK','REC"
    "OVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED') AND event_index >="
    " 1 AND (payload_document IS NULL OR (length(payload_document) BETWEEN 2 AND 65536 "
    "AND json_valid(payload_document) AND json_type(payload_document) = 'object' AND CO"
    "ALESCE((json_type(payload_document, '$.manifest_document') = 'text' AND json_valid"
    "(json_extract(payload_document, '$.manifest_document')) AND mp3_cleaner_file_paylo"
    "ad_valid(payload_document, transaction_kind) = 1 AND json_type(payload_document, '"
    "$.review_candidate_id') = 'text' AND length(json_extract(payload_document, '$.revi"
    "ew_candidate_id')) BETWEEN 1 AND 200 AND json_type(payload_document, '$.apply_auth"
    "orized') = 'true' AND json_type(payload_document, '$.source_removal_authorized') I"
    "N ('true','false') AND json_type(payload_document, '$.source') = 'text' AND length"
    "(json_extract(payload_document, '$.source')) > 0 AND json_type(payload_document, '"
    "$.target') = 'text' AND length(json_extract(payload_document, '$.target')) > 0 AND"
    " json_type(payload_document, '$.backup') = 'text' AND length(json_extract(payload_"
    "document, '$.backup')) > 0 AND json_type(payload_document, '$.staged') = 'text' AN"
    "D length(json_extract(payload_document, '$.staged')) > 0 AND json_type(payload_doc"
    "ument, '$.before') = 'object' AND json_type(payload_document, '$.before.path') = '"
    "text' AND json_type(payload_document, '$.before.size_bytes') = 'integer' AND json_"
    "extract(payload_document, '$.before.size_bytes') >= 0 AND json_type(payload_docume"
    "nt, '$.before.modified_time_ns') = 'integer' AND json_type(payload_document, '$.be"
    "fore.sha256_hex') = 'text' AND length(json_extract(payload_document, '$.before.sha"
    "256_hex')) = 64 AND json_extract(payload_document, '$.before.sha256_hex') NOT GLOB"
    " '*[^0-9a-f]*' AND (json_type(payload_document, '$.after') IS NULL OR (json_type(p"
    "ayload_document, '$.after') = 'object' AND json_type(payload_document, '$.after.pa"
    "th') = 'text' AND json_type(payload_document, '$.after.size_bytes') = 'integer' AN"
    "D json_extract(payload_document, '$.after.size_bytes') >= 0 AND json_type(payload_"
    "document, '$.after.modified_time_ns') = 'integer' AND json_type(payload_document, "
    "'$.after.sha256_hex') = 'text' AND length(json_extract(payload_document, '$.after."
    "sha256_hex')) = 64 AND json_extract(payload_document, '$.after.sha256_hex') NOT GL"
    "OB '*[^0-9a-f]*')) AND (json_type(payload_document, '$.filesystem_committed_at') I"
    "S NULL OR json_type(payload_document, '$.filesystem_committed_at') = 'text')), 0))"
    ")), \n\tCONSTRAINT uq_file_transaction_events_v2_operation_index UNIQUE (operation"
    "_id, event_index)\n)"
)

# review_decisions: its table constraints in name order (any other order is converged).
_REVIEW_DECISIONS_CURRENT = (
    'CREATE TABLE "review_decisions" (\n\tsequence INTEGER NOT NULL, \n\tid VARCHAR(36)'
    " NOT NULL, \n\tbatch_id VARCHAR(36) NOT NULL, \n\tinventory_record_id INTEGER NOT "
    "NULL, \n\tcandidate_id VARCHAR(200) NOT NULL, \n\tpath TEXT NOT NULL, \n\tdecision"
    " VARCHAR(32) NOT NULL, \n\treason TEXT, \n\tprovider VARCHAR(64) NOT NULL, \n\tpro"
    "vider_recording_id VARCHAR(200), \n\tprovider_release_id VARCHAR(200), \n\tpropose"
    "d_title TEXT NOT NULL, \n\tproposed_artist TEXT NOT NULL, \n\tproposed_album TEXT,"
    " \n\tconfidence_score FLOAT NOT NULL, \n\tdecided_at DATETIME NOT NULL, \n\tpropos"
    "ed_date VARCHAR(32), \n\tproposed_genre TEXT, \n\tproposed_composer TEXT, \n\tprop"
    "osed_producer TEXT, \n\tproposed_publisher TEXT, keep_current_filename BOOLEAN DEF"
    "AULT 0 NOT NULL, origin VARCHAR(32) DEFAULT 'manual' NOT NULL CHECK (origin IN ('m"
    "anual', 'full_auto')), \n\tPRIMARY KEY (sequence), \n\tCONSTRAINT ck_review_decisi"
    "ons_identity_time CHECK (length(id) = 36 AND substr(id, 9, 1) = '-' AND substr(id,"
    " 14, 1) = '-' AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-' AND length(r"
    "eplace(id, '-', '')) = 32 AND id = lower(id) AND lower(replace(id, '-', '')) NOT G"
    "LOB '*[^0-9a-f]*' AND length(batch_id) = 36 AND substr(batch_id, 9, 1) = '-' AND s"
    "ubstr(batch_id, 14, 1) = '-' AND substr(batch_id, 19, 1) = '-' AND substr(batch_id"
    ", 24, 1) = '-' AND length(replace(batch_id, '-', '')) = 32 AND batch_id = lower(ba"
    "tch_id) AND lower(replace(batch_id, '-', '')) NOT GLOB '*[^0-9a-f]*' AND typeof(de"
    "cided_at) = 'text' AND ((length(decided_at) = 19 AND decided_at GLOB '[0-9][0-9][0"
    "-9][0-9]-[0-9][0-9]-[0-9][0-9] [0-9][0-9]:[0-9][0-9]:[0-9][0-9]') OR (length(decid"
    "ed_at) = 26 AND decided_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9] [0-9]["
    "0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]')) AND CAST(substr(decid"
    "ed_at, 1, 4) AS INTEGER) BETWEEN 1 AND 9999 AND CAST(substr(decided_at, 6, 2) AS I"
    "NTEGER) BETWEEN 1 AND 12 AND CAST(substr(decided_at, 9, 2) AS INTEGER) BETWEEN 1 A"
    "ND CASE CAST(substr(decided_at, 6, 2) AS INTEGER) WHEN 2 THEN CASE WHEN (CAST(subs"
    "tr(decided_at, 1, 4) AS INTEGER) % 4 = 0 AND (CAST(substr(decided_at, 1, 4) AS INT"
    "EGER) % 100 != 0 OR CAST(substr(decided_at, 1, 4) AS INTEGER) % 400 = 0)) THEN 29 "
    "ELSE 28 END WHEN 4 THEN 30 WHEN 6 THEN 30 WHEN 9 THEN 30 WHEN 11 THEN 30 ELSE 31 E"
    "ND AND CAST(substr(decided_at, 12, 2) AS INTEGER) BETWEEN 0 AND 23 AND CAST(substr"
    "(decided_at, 15, 2) AS INTEGER) BETWEEN 0 AND 59 AND CAST(substr(decided_at, 18, 2"
    ") AS INTEGER) BETWEEN 0 AND 59), \n\tCONSTRAINT ck_review_decisions_shape CHECK (("
    "decision = 'approved' AND reason IS NULL) OR (decision = 'kept_unresolved' AND len"
    "gth(trim(reason)) BETWEEN 1 AND 500)), \n\tCONSTRAINT ck_review_decisions_valid_sn"
    "apshot CHECK (inventory_record_id > 0 AND length(trim(batch_id)) BETWEEN 1 AND 36 "
    "AND length(trim(candidate_id)) BETWEEN 1 AND 200 AND length(trim(path)) BETWEEN 1 "
    "AND 32767 AND length(trim(provider)) BETWEEN 1 AND 64 AND (provider_recording_id I"
    "S NULL OR length(trim(provider_recording_id)) BETWEEN 1 AND 200) AND (provider_rel"
    "ease_id IS NULL OR length(trim(provider_release_id)) BETWEEN 1 AND 200) AND length"
    "(trim(proposed_title)) BETWEEN 1 AND 4096 AND length(trim(proposed_artist)) BETWEE"
    "N 1 AND 4096 AND (proposed_album IS NULL OR length(trim(proposed_album)) BETWEEN 1"
    " AND 4096) AND confidence_score BETWEEN 0.0 AND 1.0), \n\tCONSTRAINT uq_review_dec"
    "isions_id UNIQUE (id)\n)"
)

# scan_roots: 0001 creates it only if it does not exist; an older database had it already, as
# SQLAlchemy wrote it (the same table, other spacing).
_SCAN_ROOTS_OLDER = (
    "CREATE TABLE scan_roots (\n\tid INTEGER NOT NULL, \n\tpath TEXT NOT NULL, \n\tnorm"
    "alized_path TEXT NOT NULL, \n\trecursive BOOLEAN NOT NULL, \n\tavailable BOOLEAN N"
    "OT NULL, \n\tlast_scan_started_at DATETIME, \n\tlast_scan_finished_at DATETIME, \n"
    "\tlast_error TEXT, \n\tPRIMARY KEY (id), \n\tCONSTRAINT uq_scan_roots_normalized_p"
    "ath UNIQUE (normalized_path)\n)"
)

_SCAN_ROOTS_CURRENT = (
    "CREATE TABLE scan_roots (\n        id INTEGER NOT NULL,\n        path TEXT NOT NUL"
    "L,\n        normalized_path TEXT NOT NULL,\n        recursive BOOLEAN NOT NULL,\n "
    "       available BOOLEAN NOT NULL,\n        last_scan_started_at DATETIME,\n      "
    "  last_scan_finished_at DATETIME,\n        last_error TEXT,\n        PRIMARY KEY ("
    "id),\n        CONSTRAINT uq_scan_roots_normalized_path UNIQUE (normalized_path)\n "
    "   )"
)

_INSERT_GUARD_OLDER = (
    "CREATE TRIGGER file_transaction_events_insert_guard\n        BEFORE INSERT ON file"
    "_transaction_events\n        FOR EACH ROW\n        BEGIN\n            SELECT CASE "
    "WHEN NEW.event_index != COALESCE(\n                (SELECT MAX(event_index) + 1 FR"
    "OM file_transaction_events\n                 WHERE operation_id = NEW.operation_id"
    "), 1)\n                THEN RAISE(ABORT, 'file transaction event index is not cont"
    "iguous') END;\n            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type"
    " != 'INTENT_RECORDED'\n                THEN RAISE(ABORT, 'file transaction must be"
    "gin with intent') END;\n            SELECT CASE WHEN NEW.event_index = 1 AND (\n  "
    "              (NEW.transaction_kind = 'file_apply' AND NEW.parent_operation_id IS "
    "NOT NULL)\n                OR (NEW.transaction_kind = 'file_undo' AND NEW.parent_o"
    "peration_id IS NULL))\n                THEN RAISE(ABORT, 'file transaction parent "
    "shape is invalid') END;\n            SELECT CASE WHEN NEW.event_index = 1 AND NEW."
    "transaction_kind = 'file_undo'\n                AND NOT EXISTS (\n                "
    "    SELECT 1 FROM file_transaction_events parent\n                    WHERE parent"
    ".operation_id = NEW.parent_operation_id\n                      AND parent.transact"
    "ion_kind = 'file_apply'\n                      AND parent.event_type IN ('COMMITTE"
    "D','RECOVERED_COMMITTED')\n                      AND parent.event_index = (\n     "
    "                     SELECT MAX(last.event_index) FROM file_transaction_events las"
    "t\n                          WHERE last.operation_id = NEW.parent_operation_id\n  "
    "                    )\n                ) THEN RAISE(ABORT, 'file Undo parent is no"
    "t committed') END;\n            SELECT CASE WHEN NEW.event_index = 1 AND NEW.trans"
    "action_kind = 'file_undo'\n                AND EXISTS (\n                    SELEC"
    "T 1 FROM file_transaction_events claim\n                    WHERE claim.transactio"
    "n_kind = 'file_undo'\n                      AND claim.parent_operation_id = NEW.pa"
    "rent_operation_id\n                      AND claim.event_index = (\n              "
    "            SELECT MAX(last.event_index) FROM file_transaction_events last\n      "
    "                    WHERE last.operation_id = claim.operation_id\n                "
    "      )\n                      AND claim.event_type NOT IN\n                      "
    "    ('ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED')\n                ) THEN RAI"
    "SE(ABORT, 'file Apply already has an active or completed Undo') END;\n            "
    "SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(\n                SELECT 1 FROM fi"
    "le_transaction_events previous\n                WHERE previous.operation_id = NEW."
    "operation_id\n                  AND (previous.transaction_kind != NEW.transaction_"
    "kind\n                       OR previous.parent_operation_id IS NOT NEW.parent_ope"
    "ration_id\n                       OR json_extract(COALESCE(previous.payload_docume"
    "nt, mp3_cleaner_document(previous.payload_compressed)), '$.manifest_document')\n  "
    "                        IS NOT json_extract(COALESCE(NEW.payload_document, mp3_cle"
    "aner_document(NEW.payload_compressed)), '$.manifest_document')\n                  "
    "     OR json_extract(COALESCE(previous.payload_document, mp3_cleaner_document(prev"
    "ious.payload_compressed)), '$.source')\n                          IS NOT json_extr"
    "act(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), "
    "'$.source')\n                       OR json_extract(COALESCE(previous.payload_docu"
    "ment, mp3_cleaner_document(previous.payload_compressed)), '$.target')\n           "
    "               IS NOT json_extract(COALESCE(NEW.payload_document, mp3_cleaner_docu"
    "ment(NEW.payload_compressed)), '$.target')\n                       OR json_extract"
    "(COALESCE(previous.payload_document, mp3_cleaner_document(previous.payload_compres"
    "sed)), '$.backup')\n                          IS NOT json_extract(COALESCE(NEW.pay"
    "load_document, mp3_cleaner_document(NEW.payload_compressed)), '$.backup')\n       "
    "                OR json_extract(COALESCE(previous.payload_document, mp3_cleaner_do"
    "cument(previous.payload_compressed)), '$.staged')\n                          IS NO"
    "T json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_com"
    "pressed)), '$.staged')\n                       OR json(json_extract(COALESCE(previ"
    "ous.payload_document, mp3_cleaner_document(previous.payload_compressed)), '$.befor"
    "e'))\n                          IS NOT json(json_extract(COALESCE(NEW.payload_docu"
    "ment, mp3_cleaner_document(NEW.payload_compressed)), '$.before'))\n               "
    "        OR (json_type(COALESCE(previous.payload_document, mp3_cleaner_document(pre"
    "vious.payload_compressed)), '$.after') IS NOT NULL\n                           AND"
    " json(json_extract(COALESCE(previous.payload_document, mp3_cleaner_document(previo"
    "us.payload_compressed)), '$.after'))\n                               IS NOT json(j"
    "son_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compre"
    "ssed)), '$.after')))))\n                THEN RAISE(ABORT, 'file transaction identi"
    "ty changed') END;\n            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS"
    "(\n                SELECT 1 FROM file_transaction_events previous\n               "
    " WHERE previous.operation_id = NEW.operation_id\n                  AND previous.ev"
    "ent_index = NEW.event_index - 1\n                  AND (\n                    (pre"
    "vious.event_type = 'INTENT_RECORDED' AND NEW.event_type IN\n                      "
    "('PREPARED','ABORTED','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))\n     "
    "               OR (previous.event_type = 'PREPARED' AND NEW.event_type IN\n       "
    "               ('PROMOTION_INTENT','ABORTED','RECOVERY_INTENT','RECOVERY_REQUIRED'"
    "))\n                    OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event"
    "_type IN\n                      ('FILESYSTEM_COMMITTED','TARGET_PROMOTED','ROLLED_"
    "BACK',\n                       'RECOVERY_INTENT','RECOVERY_REQUIRED'))\n          "
    "          OR (previous.event_type = 'TARGET_PROMOTED' AND NEW.event_type IN\n     "
    "                 ('SOURCE_REMOVAL_INTENT','ROLLED_BACK','RECOVERY_INTENT','RECOVER"
    "Y_REQUIRED'))\n                    OR (previous.event_type = 'SOURCE_REMOVAL_INTEN"
    "T' AND NEW.event_type IN\n                      ('FILESYSTEM_COMMITTED','ROLLED_BA"
    "CK','RECOVERY_INTENT','RECOVERY_REQUIRED'))\n                    OR (previous.even"
    "t_type = 'FILESYSTEM_COMMITTED' AND NEW.event_type IN\n                      ('PRO"
    "JECTION_INTENT','RECOVERY_REQUIRED'))\n                    OR (previous.event_type"
    " = 'PROJECTION_INTENT' AND NEW.event_type IN\n                      ('PROJECTION_U"
    "PDATED','RECOVERY_REQUIRED'))\n                    OR (previous.event_type = 'PROJ"
    "ECTION_UPDATED' AND NEW.event_type IN\n                      ('COMMITTED','RECOVER"
    "Y_REQUIRED'))\n                    OR (previous.event_type = 'RECOVERY_REQUIRED' A"
    "ND NEW.event_type = 'RECOVERY_INTENT')\n                    OR (previous.event_typ"
    "e = 'RECOVERY_INTENT' AND NEW.event_type IN\n                      ('FILESYSTEM_CO"
    "MMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED'))\n                  ))\n   "
    "             THEN RAISE(ABORT, 'illegal file transaction transition') END;\n      "
    "  END"
)

_INSERT_GUARD_CURRENT = (
    "CREATE TRIGGER file_transaction_events_insert_guard\n        BEFORE INSERT ON file"
    "_transaction_events\n        FOR EACH ROW\n        BEGIN\n            SELECT CASE "
    "WHEN NOT json_valid(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payloa"
    "d_compressed)))\n                THEN RAISE(ABORT, 'file transaction payload is no"
    "t valid JSON') END;\n            SELECT CASE WHEN NEW.event_index != COALESCE(\n  "
    "              (SELECT MAX(event_index) + 1 FROM file_transaction_events\n         "
    "        WHERE operation_id = NEW.operation_id), 1)\n                THEN RAISE(ABO"
    "RT, 'file transaction event index is not contiguous') END;\n            SELECT CAS"
    "E WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'\n              "
    "  THEN RAISE(ABORT, 'file transaction must begin with intent') END;\n            S"
    "ELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = 'file_apply'\n     "
    "           AND NOT EXISTS (\n                    SELECT 1 FROM review_decisions de"
    "cision\n                    WHERE decision.id = json_extract(\n                   "
    "     json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_"
    "compressed)), '$.manifest_document'), '$.decision_id')\n                      AND "
    "decision.candidate_id = json_extract(\n                        COALESCE(NEW.payloa"
    "d_document, mp3_cleaner_document(NEW.payload_compressed)), '$.review_candidate_id'"
    ")\n                      AND decision.path = json_extract(COALESCE(NEW.payload_doc"
    "ument, mp3_cleaner_document(NEW.payload_compressed)), '$.source')\n               "
    "       AND decision.decision = 'approved'\n                      AND decision.prop"
    "osed_title = json_extract(\n                        json_extract(COALESCE(NEW.payl"
    "oad_document, mp3_cleaner_document(NEW.payload_compressed)), '$.manifest_document'"
    "),\n                        '$.managed_values.title')\n                      AND d"
    "ecision.proposed_artist = json_extract(\n                        json_extract(COAL"
    "ESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.manif"
    "est_document'),\n                        '$.managed_values.artist')\n             "
    "         AND decision.proposed_album IS json_extract(\n                        jso"
    "n_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compress"
    "ed)), '$.manifest_document'),\n                        '$.managed_values.album')\n"
    "                ) THEN RAISE(ABORT, 'file Apply lacks durable Review authority') E"
    "ND;\n            SELECT CASE WHEN NEW.event_index = 1 AND (\n                (NEW."
    "transaction_kind = 'file_apply' AND NEW.parent_operation_id IS NOT NULL)\n        "
    "        OR (NEW.transaction_kind = 'file_undo' AND NEW.parent_operation_id IS NULL"
    "))\n                THEN RAISE(ABORT, 'file transaction parent shape is invalid') "
    "END;\n            SELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = "
    "'file_undo'\n                AND NOT EXISTS (\n                    SELECT 1 FROM f"
    "ile_transaction_events parent\n                    WHERE parent.operation_id = NEW"
    ".parent_operation_id\n                      AND parent.transaction_kind = 'file_ap"
    "ply'\n                      AND parent.event_type IN ('COMMITTED','RECOVERED_COMMI"
    "TTED')\n                      AND parent.event_index = (\n                        "
    "  SELECT MAX(last.event_index) FROM file_transaction_events last\n                "
    "          WHERE last.operation_id = NEW.parent_operation_id\n                     "
    " )\n                ) THEN RAISE(ABORT, 'file Undo parent is not committed') END;"
    "\n            SELECT CASE WHEN NEW.event_index = 1 AND NEW.transaction_kind = 'fil"
    "e_undo'\n                AND EXISTS (\n                    SELECT 1 FROM file_tran"
    "saction_events claim\n                    WHERE claim.transaction_kind = 'file_und"
    "o'\n                      AND claim.parent_operation_id = NEW.parent_operation_id"
    "\n                      AND claim.event_index = (\n                          SELEC"
    "T MAX(last.event_index) FROM file_transaction_events last\n                       "
    "   WHERE last.operation_id = claim.operation_id\n                      )\n        "
    "              AND claim.event_type NOT IN\n                          ('ABORTED','R"
    "OLLED_BACK','RECOVERED_NOT_PROMOTED')\n                ) THEN RAISE(ABORT, 'file A"
    "pply already has an active or completed Undo') END;\n            SELECT CASE WHEN "
    "NEW.event_index > 1 AND EXISTS(\n                SELECT 1 FROM file_transaction_ev"
    "ents previous\n                WHERE previous.operation_id = NEW.operation_id\n   "
    "               AND (previous.transaction_kind != NEW.transaction_kind\n           "
    "            OR previous.parent_operation_id IS NOT NEW.parent_operation_id\n      "
    "                 OR json_extract(COALESCE(previous.payload_document, mp3_cleaner_d"
    "ocument(previous.payload_compressed)), '$.manifest_document')\n                   "
    "       IS NOT json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW"
    ".payload_compressed)), '$.manifest_document')\n                       OR json_extr"
    "act(COALESCE(previous.payload_document, mp3_cleaner_document(previous.payload_comp"
    "ressed)), '$.source')\n                          IS NOT json_extract(COALESCE(NEW."
    "payload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.source')\n    "
    "                   OR json_extract(COALESCE(previous.payload_document, mp3_cleaner"
    "_document(previous.payload_compressed)), '$.target')\n                          IS"
    " NOT json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_"
    "compressed)), '$.target')\n                       OR json_extract(COALESCE(previou"
    "s.payload_document, mp3_cleaner_document(previous.payload_compressed)), '$.backup'"
    ")\n                          IS NOT json_extract(COALESCE(NEW.payload_document, mp"
    "3_cleaner_document(NEW.payload_compressed)), '$.backup')\n                       O"
    "R json_extract(COALESCE(previous.payload_document, mp3_cleaner_document(previous.p"
    "ayload_compressed)), '$.staged')\n                          IS NOT json_extract(CO"
    "ALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.sta"
    "ged')\n                       OR json(json_extract(COALESCE(previous.payload_docum"
    "ent, mp3_cleaner_document(previous.payload_compressed)), '$.before'))\n           "
    "               IS NOT json(json_extract(COALESCE(NEW.payload_document, mp3_cleaner"
    "_document(NEW.payload_compressed)), '$.before'))\n                       OR (json_"
    "type(COALESCE(previous.payload_document, mp3_cleaner_document(previous.payload_com"
    "pressed)), '$.after') IS NOT NULL\n                           AND json(json_extrac"
    "t(COALESCE(previous.payload_document, mp3_cleaner_document(previous.payload_compre"
    "ssed)), '$.after'))\n                               IS NOT json(json_extract(COALE"
    "SCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.after'"
    ")))))\n                THEN RAISE(ABORT, 'file transaction identity changed') END;"
    "\n            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(\n              "
    "  SELECT 1 FROM file_transaction_events previous\n                WHERE previous.o"
    "peration_id = NEW.operation_id\n                  AND previous.event_index = NEW.e"
    "vent_index - 1\n                  AND (\n                    (previous.event_type "
    "= 'INTENT_RECORDED' AND NEW.event_type IN\n                      ('PREPARED','ABOR"
    "TED','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))\n                    OR"
    " (previous.event_type = 'PREPARED' AND NEW.event_type IN\n                      ('"
    "PROMOTION_INTENT','ABORTED','RECOVERY_INTENT','RECOVERY_REQUIRED'))\n             "
    "       OR (previous.event_type = 'PROMOTION_INTENT' AND NEW.event_type IN\n       "
    "               ('FILESYSTEM_COMMITTED','TARGET_PROMOTED','ROLLED_BACK',\n         "
    "              'RECOVERY_INTENT','RECOVERY_REQUIRED'))\n                    OR (pre"
    "vious.event_type = 'TARGET_PROMOTED' AND NEW.event_type IN\n                      "
    "('SOURCE_REMOVAL_INTENT','ROLLED_BACK','RECOVERY_INTENT','RECOVERY_REQUIRED'))\n  "
    "                  OR (previous.event_type = 'SOURCE_REMOVAL_INTENT' AND NEW.event_"
    "type IN\n                      ('FILESYSTEM_COMMITTED','ROLLED_BACK','RECOVERY_INT"
    "ENT','RECOVERY_REQUIRED'))\n                    OR (previous.event_type = 'FILESYS"
    "TEM_COMMITTED' AND NEW.event_type IN\n                      ('PROJECTION_INTENT','"
    "RECOVERY_REQUIRED'))\n                    OR (previous.event_type = 'PROJECTION_IN"
    "TENT' AND NEW.event_type IN\n                      ('PROJECTION_UPDATED','RECOVERY"
    "_REQUIRED'))\n                    OR (previous.event_type = 'PROJECTION_UPDATED' A"
    "ND NEW.event_type IN\n                      ('COMMITTED','RECOVERY_REQUIRED'))\n  "
    "                  OR (previous.event_type = 'RECOVERY_REQUIRED' AND NEW.event_type"
    " = 'RECOVERY_INTENT')\n                    OR (previous.event_type = 'RECOVERY_INT"
    "ENT' AND NEW.event_type IN\n                      ('FILESYSTEM_COMMITTED','RECOVER"
    "ED_NOT_PROMOTED','RECOVERY_REQUIRED'))\n                  ))\n                THEN"
    " RAISE(ABORT, 'illegal file transaction transition') END;\n        END"
)

_UNDO_PARENT_GUARD_OLDER = (
    "CREATE TRIGGER file_undo_parent_payload_guard\n        BEFORE INSERT ON file_trans"
    "action_events\n        FOR EACH ROW\n        WHEN NEW.transaction_kind = 'file_und"
    "o' AND NEW.event_index = 1\n        BEGIN\n            SELECT CASE WHEN NOT EXISTS"
    " (\n                SELECT 1\n                FROM file_transaction_events AS pare"
    "nt\n                WHERE parent.operation_id = NEW.parent_operation_id\n         "
    "         AND parent.transaction_kind = 'file_apply'\n                  AND parent."
    "event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')\n                  AND json_ext"
    "ract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)),"
    " '$.manifest_document')\n                      IS json_extract(COALESCE(parent.pay"
    "load_document, mp3_cleaner_document(parent.payload_compressed)), '$.manifest_docum"
    "ent')\n                  AND json_extract(COALESCE(NEW.payload_document, mp3_clean"
    "er_document(NEW.payload_compressed)), '$.review_candidate_id')\n                  "
    "    IS json_extract(COALESCE(parent.payload_document, mp3_cleaner_document(parent."
    "payload_compressed)), '$.review_candidate_id')\n                  AND json_extract"
    "(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), '$."
    "apply_authorized')\n                      IS json_extract(COALESCE(parent.payload_"
    "document, mp3_cleaner_document(parent.payload_compressed)), '$.apply_authorized')"
    "\n                  AND json_extract(COALESCE(NEW.payload_document, mp3_cleaner_do"
    "cument(NEW.payload_compressed)), '$.source_removal_authorized')\n                 "
    "     IS json_extract(COALESCE(parent.payload_document, mp3_cleaner_document(parent"
    ".payload_compressed)), '$.source_removal_authorized')\n                  AND json_"
    "extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed"
    ")), '$.source')\n                      IS json_extract(COALESCE(parent.payload_doc"
    "ument, mp3_cleaner_document(parent.payload_compressed)), '$.source')\n            "
    "      AND json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.pay"
    "load_compressed)), '$.target')\n                      IS json_extract(COALESCE(par"
    "ent.payload_document, mp3_cleaner_document(parent.payload_compressed)), '$.target'"
    ")\n                  AND json_extract(COALESCE(NEW.payload_document, mp3_cleaner_d"
    "ocument(NEW.payload_compressed)), '$.backup')\n                      IS json_extra"
    "ct(COALESCE(parent.payload_document, mp3_cleaner_document(parent.payload_compresse"
    "d)), '$.backup')\n                  AND json_extract(COALESCE(NEW.payload_document"
    ", mp3_cleaner_document(NEW.payload_compressed)), '$.before')\n                    "
    "  = json_extract(COALESCE(parent.payload_document, mp3_cleaner_document(parent.pay"
    "load_compressed)), '$.after')\n            ) THEN RAISE(ABORT, 'file Undo payload "
    "does not match committed Apply parent') END;\n        END"
)

_UNDO_PARENT_GUARD_CURRENT = (
    "CREATE TRIGGER file_undo_parent_payload_guard\n        BEFORE INSERT ON file_trans"
    "action_events\n        FOR EACH ROW\n        WHEN NEW.transaction_kind = 'file_und"
    "o' AND NEW.event_index = 1\n        BEGIN\n            SELECT CASE WHEN NOT EXISTS"
    " (\n                SELECT 1\n                FROM file_transaction_events AS pare"
    "nt\n                WHERE parent.operation_id = NEW.parent_operation_id\n         "
    "         AND parent.transaction_kind = 'file_apply'\n                  AND parent."
    "event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')\n                  AND mp3_clea"
    "ner_file_undo_parent_valid(\n                      NEW.operation_id,\n            "
    "          COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compress"
    "ed)),\n                      COALESCE(parent.payload_document, mp3_cleaner_documen"
    "t(parent.payload_compressed))\n                  ) = 1\n            ) THEN RAISE(A"
    "BORT, 'file Undo payload does not match committed Apply parent') END;\n        END"
)

_STORED_PAYLOAD_OLDER = (
    "CREATE TRIGGER trg_file_event_stored_payload\n        BEFORE INSERT ON file_transa"
    "ction_events\n        FOR EACH ROW\n        BEGIN\n            SELECT CASE WHEN (N"
    "EW.payload_document IS NULL) = (NEW.payload_compressed IS NULL)\n                T"
    "HEN RAISE(ABORT, 'file transaction payload must be stored exactly once') END;\n   "
    "         SELECT CASE WHEN NEW.payload_compressed IS NOT NULL\n                AND "
    "NOT (length(mp3_cleaner_document(NEW.payload_compressed)) BETWEEN 2 AND 65536 AND "
    "json_valid(mp3_cleaner_document(NEW.payload_compressed)) AND json_type(mp3_cleaner"
    "_document(NEW.payload_compressed)) = 'object' AND COALESCE((json_type(mp3_cleaner_"
    "document(NEW.payload_compressed), '$.manifest_document') = 'text' AND json_valid(j"
    "son_extract(mp3_cleaner_document(NEW.payload_compressed), '$.manifest_document')) "
    "AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.source') = 'text' A"
    "ND length(json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.source')) "
    "> 0 AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.target') = 'tex"
    "t' AND length(json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.target"
    "')) > 0 AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.backup') = "
    "'text' AND length(json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.ba"
    "ckup')) > 0 AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.staged'"
    ") = 'text' AND length(json_extract(mp3_cleaner_document(NEW.payload_compressed), '"
    "$.staged')) > 0 AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.bef"
    "ore') = 'object' AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.be"
    "fore.path') = 'text' AND json_type(mp3_cleaner_document(NEW.payload_compressed), '"
    "$.before.size_bytes') = 'integer' AND json_extract(mp3_cleaner_document(NEW.payloa"
    "d_compressed), '$.before.size_bytes') >= 0 AND json_type(mp3_cleaner_document(NEW."
    "payload_compressed), '$.before.modified_time_ns') = 'integer' AND json_type(mp3_cl"
    "eaner_document(NEW.payload_compressed), '$.before.sha256_hex') = 'text' AND length"
    "(json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.before.sha256_hex')"
    ") = 64 AND json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.before.sh"
    "a256_hex') NOT GLOB '*[^0-9a-f]*' AND (json_type(mp3_cleaner_document(NEW.payload_"
    "compressed), '$.after') IS NULL OR (json_type(mp3_cleaner_document(NEW.payload_com"
    "pressed), '$.after') = 'object' AND json_type(mp3_cleaner_document(NEW.payload_com"
    "pressed), '$.after.path') = 'text' AND json_type(mp3_cleaner_document(NEW.payload_"
    "compressed), '$.after.size_bytes') = 'integer' AND json_extract(mp3_cleaner_docume"
    "nt(NEW.payload_compressed), '$.after.size_bytes') >= 0 AND json_type(mp3_cleaner_d"
    "ocument(NEW.payload_compressed), '$.after.modified_time_ns') = 'integer' AND json_"
    "type(mp3_cleaner_document(NEW.payload_compressed), '$.after.sha256_hex') = 'text' "
    "AND length(json_extract(mp3_cleaner_document(NEW.payload_compressed), '$.after.sha"
    "256_hex')) = 64 AND json_extract(mp3_cleaner_document(NEW.payload_compressed), '$."
    "after.sha256_hex') NOT GLOB '*[^0-9a-f]*')) AND (json_type(mp3_cleaner_document(NE"
    "W.payload_compressed), '$.filesystem_committed_at') IS NULL OR json_type(mp3_clean"
    "er_document(NEW.payload_compressed), '$.filesystem_committed_at') = 'text')), 0))"
    "\n                THEN RAISE(ABORT, 'compressed file transaction payload has an in"
    "valid shape') END;\n            SELECT CASE WHEN (NEW.payload_compressed IS NOT NU"
    "LL OR NEW.manifest_decision_id IS NOT NULL OR NEW.before_size_bytes IS NOT NULL OR"
    " NEW.before_sha256 IS NOT NULL)\n                AND (NOT json_valid(COALESCE(NEW."
    "payload_document, mp3_cleaner_document(NEW.payload_compressed))) OR NEW.manifest_d"
    "ecision_id IS NOT json_extract(json_extract(COALESCE(NEW.payload_document, mp3_cle"
    "aner_document(NEW.payload_compressed)), '$.manifest_document'), '$.decision_id') O"
    "R NEW.before_size_bytes IS NOT json_extract(COALESCE(NEW.payload_document, mp3_cle"
    "aner_document(NEW.payload_compressed)), '$.before.size_bytes') OR NEW.before_sha25"
    "6 IS NOT json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payl"
    "oad_compressed)), '$.before.sha256_hex'))\n                THEN RAISE(ABORT, 'file"
    " transaction lookup columns do not match the payload') END;\n        END"
)

_STORED_PAYLOAD_CURRENT = (
    "CREATE TRIGGER trg_file_event_stored_payload\n        BEFORE INSERT ON file_transa"
    "ction_events\n        FOR EACH ROW\n        BEGIN\n            SELECT CASE WHEN (N"
    "EW.payload_document IS NULL) = (NEW.payload_compressed IS NULL)\n                T"
    "HEN RAISE(ABORT, 'file transaction payload must be stored exactly once') END;\n   "
    "         SELECT CASE WHEN NEW.payload_compressed IS NOT NULL\n                AND "
    "NOT (length(mp3_cleaner_document(NEW.payload_compressed)) BETWEEN 2 AND 65536 AND "
    "json_valid(mp3_cleaner_document(NEW.payload_compressed)) AND json_type(mp3_cleaner"
    "_document(NEW.payload_compressed)) = 'object' AND COALESCE((json_type(mp3_cleaner_"
    "document(NEW.payload_compressed), '$.manifest_document') = 'text' AND json_valid(j"
    "son_extract(mp3_cleaner_document(NEW.payload_compressed), '$.manifest_document')) "
    "AND mp3_cleaner_file_payload_valid(mp3_cleaner_document(NEW.payload_compressed), N"
    "EW.transaction_kind) = 1 AND json_type(mp3_cleaner_document(NEW.payload_compressed"
    "), '$.review_candidate_id') = 'text' AND length(json_extract(mp3_cleaner_document("
    "NEW.payload_compressed), '$.review_candidate_id')) BETWEEN 1 AND 200 AND json_type"
    "(mp3_cleaner_document(NEW.payload_compressed), '$.apply_authorized') = 'true' AND "
    "json_type(mp3_cleaner_document(NEW.payload_compressed), '$.source_removal_authoriz"
    "ed') IN ('true','false') AND json_type(mp3_cleaner_document(NEW.payload_compressed"
    "), '$.source') = 'text' AND length(json_extract(mp3_cleaner_document(NEW.payload_c"
    "ompressed), '$.source')) > 0 AND json_type(mp3_cleaner_document(NEW.payload_compre"
    "ssed), '$.target') = 'text' AND length(json_extract(mp3_cleaner_document(NEW.paylo"
    "ad_compressed), '$.target')) > 0 AND json_type(mp3_cleaner_document(NEW.payload_co"
    "mpressed), '$.backup') = 'text' AND length(json_extract(mp3_cleaner_document(NEW.p"
    "ayload_compressed), '$.backup')) > 0 AND json_type(mp3_cleaner_document(NEW.payloa"
    "d_compressed), '$.staged') = 'text' AND length(json_extract(mp3_cleaner_document(N"
    "EW.payload_compressed), '$.staged')) > 0 AND json_type(mp3_cleaner_document(NEW.pa"
    "yload_compressed), '$.before') = 'object' AND json_type(mp3_cleaner_document(NEW.p"
    "ayload_compressed), '$.before.path') = 'text' AND json_type(mp3_cleaner_document(N"
    "EW.payload_compressed), '$.before.size_bytes') = 'integer' AND json_extract(mp3_cl"
    "eaner_document(NEW.payload_compressed), '$.before.size_bytes') >= 0 AND json_type("
    "mp3_cleaner_document(NEW.payload_compressed), '$.before.modified_time_ns') = 'inte"
    "ger' AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.before.sha256_"
    "hex') = 'text' AND length(json_extract(mp3_cleaner_document(NEW.payload_compressed"
    "), '$.before.sha256_hex')) = 64 AND json_extract(mp3_cleaner_document(NEW.payload_"
    "compressed), '$.before.sha256_hex') NOT GLOB '*[^0-9a-f]*' AND (json_type(mp3_clea"
    "ner_document(NEW.payload_compressed), '$.after') IS NULL OR (json_type(mp3_cleaner"
    "_document(NEW.payload_compressed), '$.after') = 'object' AND json_type(mp3_cleaner"
    "_document(NEW.payload_compressed), '$.after.path') = 'text' AND json_type(mp3_clea"
    "ner_document(NEW.payload_compressed), '$.after.size_bytes') = 'integer' AND json_e"
    "xtract(mp3_cleaner_document(NEW.payload_compressed), '$.after.size_bytes') >= 0 AN"
    "D json_type(mp3_cleaner_document(NEW.payload_compressed), '$.after.modified_time_n"
    "s') = 'integer' AND json_type(mp3_cleaner_document(NEW.payload_compressed), '$.aft"
    "er.sha256_hex') = 'text' AND length(json_extract(mp3_cleaner_document(NEW.payload_"
    "compressed), '$.after.sha256_hex')) = 64 AND json_extract(mp3_cleaner_document(NEW"
    ".payload_compressed), '$.after.sha256_hex') NOT GLOB '*[^0-9a-f]*')) AND (json_typ"
    "e(mp3_cleaner_document(NEW.payload_compressed), '$.filesystem_committed_at') IS NU"
    "LL OR json_type(mp3_cleaner_document(NEW.payload_compressed), '$.filesystem_commit"
    "ted_at') = 'text')), 0))\n                THEN RAISE(ABORT, 'compressed file trans"
    "action payload has an invalid shape') END;\n            SELECT CASE WHEN (NEW.payl"
    "oad_compressed IS NOT NULL OR NEW.manifest_decision_id IS NOT NULL OR NEW.before_s"
    "ize_bytes IS NOT NULL OR NEW.before_sha256 IS NOT NULL)\n                AND (NOT "
    "json_valid(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compres"
    "sed))) OR NEW.manifest_decision_id IS NOT json_extract(json_extract(COALESCE(NEW.p"
    "ayload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.manifest_docume"
    "nt'), '$.decision_id') OR NEW.before_size_bytes IS NOT json_extract(COALESCE(NEW.p"
    "ayload_document, mp3_cleaner_document(NEW.payload_compressed)), '$.before.size_byt"
    "es') OR NEW.before_sha256 IS NOT json_extract(COALESCE(NEW.payload_document, mp3_c"
    "leaner_document(NEW.payload_compressed)), '$.before.sha256_hex'))\n               "
    " THEN RAISE(ABORT, 'file transaction lookup columns do not match the payload') END"
    ";\n        END"
)


# (type, name, older text, current text), in the order they are converged: the tables first. No
# older text: any text that differs from the current one only in its table constraints' order.
DEFINITIONS: tuple[tuple[str, str, str | None, str], ...] = (
    ("table", _JOURNAL, _FILE_EVENTS_OLDER, _FILE_EVENTS_CURRENT),
    ("table", _REVIEW_DECISIONS, None, _REVIEW_DECISIONS_CURRENT),
    ("table", "scan_roots", _SCAN_ROOTS_OLDER, _SCAN_ROOTS_CURRENT),
    (
        "trigger",
        "file_transaction_events_insert_guard",
        _INSERT_GUARD_OLDER,
        _INSERT_GUARD_CURRENT,
    ),
    (
        "trigger",
        "file_undo_parent_payload_guard",
        _UNDO_PARENT_GUARD_OLDER,
        _UNDO_PARENT_GUARD_CURRENT,
    ),
    ("trigger", "trg_file_event_stored_payload", _STORED_PAYLOAD_OLDER, _STORED_PAYLOAD_CURRENT),
)
# 0001 creates scan_roots only when it does not exist, so a development database made before it
# can have any text of its own (tests/integration/test_database.py): only the known older text
# is converged, and any other is left as it is (its columns may differ, defaults included).
_KEPT_WHEN_UNKNOWN = frozenset({"scan_roots"})
# How each converged table is checked inside the transaction: the journal's indexes are not
# touched, so quick_check (its rows, every CHECK and NOT NULL, the b-tree) is enough there.
_TABLE_CHECKS = {
    _JOURNAL: "quick_check",
    _REVIEW_DECISIONS: "integrity_check",
    "scan_roots": "integrity_check",
}


class SchemaConvergeError(RuntimeError):
    """A definition is unknown or did not verify; the migration's transaction is rolled back."""


def _scalar(bind: Connection, sql: str, *parameters: Any) -> Any:
    return bind.exec_driver_sql(sql, tuple(parameters)).scalar()


def _object_sql(bind: Connection, kind: str, name: str) -> str:
    sql = _scalar(bind, "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", kind, name)
    if not isinstance(sql, str):
        raise SchemaConvergeError(f"The {kind} {name} was not found. Nothing was changed.")
    return sql


def _constraints_in_name_order(sql: str) -> str | None:
    """``sql`` (a CREATE TABLE text) with its table constraints in name order; ``None`` when the
    text is not columns and keys followed by named constraints, one per item."""

    opening = sql.find("(\n\t")
    closing = sql.rfind("\n)")
    if opening < 0 or closing <= opening:
        return None
    items = sql[opening + 3 : closing].split(_ITEM_SEPARATOR)
    first = next(
        (index for index, item in enumerate(items) if item.startswith("CONSTRAINT ")), len(items)
    )
    plain, constraints = items[:first], items[first:]
    if any(item.startswith("CONSTRAINT ") for item in plain) or not all(
        item.startswith("CONSTRAINT ") for item in constraints
    ):
        return None
    ordered = sorted(constraints, key=lambda item: item.split(" ", 2)[1])
    return sql[: opening + 3] + _ITEM_SEPARATOR.join(plain + ordered) + sql[closing:]


def _plan(bind: Connection) -> list[tuple[str, str, str, str]]:
    """The definitions that still have their older text (read-only; an unknown text aborts,
    except ``scan_roots``', which is kept)."""

    plan: list[tuple[str, str, str, str]] = []
    for kind, name, older, current in DEFINITIONS:
        sql = _object_sql(bind, kind, name)
        if sql == current:
            continue
        if sql != older and not (older is None and _constraints_in_name_order(sql) == current):
            if name in _KEPT_WHEN_UNKNOWN:
                _LOG.info("Migration 0092: %s keeps its own definition", name)
                continue
            raise SchemaConvergeError(
                f"The {kind} {name} has a definition this version does not know, so the "
                "database cannot be given the current schema. Nothing was changed. Restore the "
                "database from a backup made by MP3 Cleaner, or report the problem."
            )
        plan.append((kind, name, sql, current))
    return plan


def _pragma_rows(bind: Connection, pragma: str, table: str) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in bind.exec_driver_sql(f'PRAGMA {pragma}("{table}")').all()]


def _shape(bind: Connection, table: str) -> tuple[list[tuple[Any, ...]], ...]:
    """What a text-only edit must leave unchanged: columns, indexes and foreign keys."""

    return (
        _pragma_rows(bind, "table_xinfo", table),
        sorted(_pragma_rows(bind, "index_list", table)),
        _pragma_rows(bind, "foreign_key_list", table),
    )


def _replace_table_text(bind: Connection, table: str, old: str, new: str) -> None:
    """Change ``table``'s CREATE text with SQLite's documented writable_schema procedure."""

    before = _shape(bind, table)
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
                raise SchemaConvergeError(
                    f"The table text of {table} did not match exactly once ({changed})."
                )
            bind.exec_driver_sql(f"PRAGMA schema_version = {version + 1}")
        finally:
            bind.exec_driver_sql("PRAGMA writable_schema=OFF")
    finally:
        if defensive and callable(set_config):
            set_config(defensive_flag, True)
    if _object_sql(bind, "table", table) != new or _shape(bind, table) != before:
        raise SchemaConvergeError(
            f"The table {table} did not reload as expected after the schema edit; "
            "the migration was rolled back."
        )


def _check_table(bind: Connection, table: str) -> None:
    """``PRAGMA quick_check`` or ``integrity_check`` of ``table`` says ``ok``, or abort."""

    pragma = _TABLE_CHECKS[table]
    # The one step that grows with the rows (about 10 s for 1.3 million journal events).
    _LOG.info("Migration 0092: PRAGMA %s of %s (every row) ...", pragma, table)
    started = time.monotonic()
    rows = [str(row[0]) for row in bind.exec_driver_sql(f"PRAGMA {pragma}('{table}')").all()]
    _LOG.info("Migration 0092: %s of %s took %.1f s", pragma, table, time.monotonic() - started)
    if rows != ["ok"]:
        raise SchemaConvergeError(
            f"PRAGMA {pragma} of {table} after the schema edit did not say ok: "
            f"{'; '.join(rows[:5])}. The migration was rolled back."
        )


def _triggers(bind: Connection, table: str) -> list[tuple[str, str]]:
    """``table``'s triggers in the order they were created (and fire)."""

    return [
        (str(name), str(sql))
        for name, sql in bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ? "
            "ORDER BY rowid",
            (table,),
        ).all()
    ]


def _recreate_triggers(bind: Connection, table: str, replacements: dict[str, str]) -> None:
    """Give ``replacements``' triggers their new text, keeping every trigger's place."""

    before = _triggers(bind, table)
    names = [name for name, _sql in before]
    first = min(names.index(name) for name in replacements)
    tail = before[first:]
    expected = [(name, replacements.get(name, sql)) for name, sql in before]
    for name, _sql in tail:
        bind.exec_driver_sql(f'DROP TRIGGER "{name}"')
    for name, sql in tail:
        bind.exec_driver_sql(replacements.get(name, sql))
    if _triggers(bind, table) != expected:
        raise SchemaConvergeError(
            f"The triggers of {table} did not come back in their order with the expected "
            "texts; the migration was rolled back."
        )


def upgrade() -> None:
    bind = op.get_bind()
    started = time.monotonic()
    plan = _plan(bind)
    if not plan:
        return
    _LOG.info(
        "Migration 0092: giving %s the current definition (no row changes)",
        ", ".join(name for _kind, name, _older, _current in plan),
    )
    tables = [(name, older, current) for kind, name, older, current in plan if kind == "table"]
    triggers = {name: current for kind, name, _older, current in plan if kind == "trigger"}
    if not tables:
        # A write opens the migration's transaction, so a failure rolls back every step (a
        # DROP TRIGGER outside a transaction would be committed at once).
        bind.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    for name, older, current in tables:
        _replace_table_text(bind, name, older, current)
    for name, _older, _current in tables:
        _check_table(bind, name)
    if triggers:
        _recreate_triggers(bind, _JOURNAL, triggers)
    for kind, name, _known, current in DEFINITIONS:
        if name in _KEPT_WHEN_UNKNOWN and name not in {item[1] for item in plan}:
            continue
        if _object_sql(bind, kind, name) != current:
            raise SchemaConvergeError(
                f"The {kind} {name} did not get its current text; the migration was rolled back."
            )
    _LOG.info("Migration 0092: done in %.1f s", time.monotonic() - started)


def downgrade() -> None:
    """Keep the converged definitions: they are the ones 0091 creates in a new database."""
