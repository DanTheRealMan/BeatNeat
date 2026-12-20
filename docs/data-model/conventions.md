# Conventions

**[Data model and data dictionary](../data-model.md)** · Previous: [Overview](overview.md) · Next: [Scan and inventory](scan-and-inventory.md)

The tables share a few patterns: how rows are identified, how times, paths and files are written
down, how JSON documents and journals are shaped, and how a preview becomes a confirmed change.
This page explains them once, so the table pages can stay short.

## Contents

- [Reading a table page](#reading-a-table-page)
- [Identifiers](#identifiers)
- [Times and sizes](#times-and-sizes)
- [Paths and a file's identity](#paths-and-a-files-identity)
- [JSON documents and compressed storage](#json-documents-and-compressed-storage)
- [Journals](#journals)
- [Previews, plans and confirmations](#previews-plans-and-confirmations)
- [Derived data and change counters](#derived-data-and-change-counters)
- [Keys, foreign keys and triggers](#keys-foreign-keys-and-triggers)

## Reading a table page

Each table has the same parts:

- **The purpose:** what one row is and why the table exists.
- **Written by and Read by:** the features that change the rows and the features that depend on
  them ([How data is used](how-data-is-used.md) lists the same per feature).
- **Kept:** when rows are added, changed and removed.
- **Columns:** the name, the declared SQLite type, whether a value is required, and its meaning.
  The *Allowed* values come from the table's CHECK constraints, the *Default* from the schema.
- **JSON fields:** the main fields of each JSON column. A dotted name such as `before.sha256` is
  a field inside another.
- **Keys, indexes and triggers:** as SQLite reports them.

SQLite types are loose: `VARCHAR(32)` is text whose length the app and the CHECK constraints keep
within 32 characters, `BOOLEAN` is `0` or `1`, and `DATETIME` is text.

## Identifiers

| Kind | Looks like | Used for |
|---|---|---|
| Row number | `id` or `sequence`, an integer that only grows | Tracks, journal events, snapshots |
| UUID | 36 characters, `3f2a…-…`, lower case | Review decisions, research runs, scan jobs |
| Operation id | 32 lower-case hexadecimal characters | One write, removal or Plex change, the same in every event of it |
| Run id | 32 lower-case hexadecimal characters | One operation run (a long job) and the tables that belong to it |
| Confirmation id | Random text returned by a preview | The one execution that preview allows |

A table that refers to a track uses the track's `inventory_records.id`, usually in a column named
`inventory_record_id`, `track_id` or `inventory_id`.

## Times and sizes

- **`DATETIME` columns** hold UTC as text: `2026-01-31 14:05:09`, sometimes with microseconds.
- **Columns ending in `_at`** that are declared as text hold ISO 8601 with the UTC offset, such as
  `2026-01-31T14:05:09+00:00`.
- **Columns ending in `_ns`** hold a file system time in nanoseconds since 1970-01-01 UTC, exactly
  as the operating system reports it. **`_ms`** columns are milliseconds since 1970.
- **Durations** are in seconds (`duration_seconds`), sizes in bytes (`size_bytes`), costs in
  millionths of a US dollar (`cost_microusd`).

## Paths and a file's identity

- **`path`** is the full path as the operating system gave it, for example
  `D:\Music\Artist\Album\01 Title.mp3` or `\\nas\music\Artist\Album\01 Title.flac`. A mapped drive
  stays a drive letter: BeatNeat never resolves it to the share behind it.
- **`normalized_path`** is the same path as a lookup key: absolute, with letter case and separators
  folded the way the operating system compares paths. Unique keys use it, so one file has one row.
- **A file's identity** is its size, its modification time and, where a write needs proof, the
  SHA-256 of its bytes. A row that remembers something about a file (a check, a profile, a cover
  fact) counts only while the file still has the identity it was read from.

> [!NOTE]
> Paths reveal how a library is arranged and may contain user names. The database is private data:
> see [Privacy and safety](privacy-and-safety.md).

## JSON documents and compressed storage

Columns named `*_document`, `*_json`, `document`, `payload` or `details` hold JSON text. Most have
a CHECK constraint that the text is valid JSON of the right type and size, so a malformed document
can never be stored.

- **Compressed storage.** The large documents (journal payloads, provider results, the cache,
  fingerprints and approved snapshots) are stored compressed once they pass 512 bytes, while
  **Database compression** is on. A compressed value is a BLOB that starts with a short marker and
  holds zlib data; the app reads it back exactly, character for character.
- **Journals keep both forms apart.** In `file_transaction_events` and
  `artwork_transaction_events`, `payload_document` holds the plain text and `payload_compressed`
  the compressed form; exactly one of them is set. The lookup columns beside them (the decision,
  the size and digest before the write) are copied out of the payload so that searches never have
  to open it.
- **Make the database smaller** in **Settings > Backups and recovery > Database size** converts
  older documents to the compressed form; it is the only change the journals' guards allow.

## Journals

Most tables named `*_events` are journals. A journal records each change as a series of events,
and a row is never changed or removed once it is written.

| Column | Meaning |
|---|---|
| `sequence` | The event's place in the whole journal. |
| `operation_id` (or `repair_id`, `conversion_id`, `carry_id`, `edit_id`) | The change the event belongs to. |
| `event_index` | The event's number within that change, from 1. |
| `parent_operation_id` | For an Undo, the change it reverses. |
| `transaction_kind` | What kind of change it is, such as an Apply or an Undo. |
| `event_type` | The step reached, such as `INTENT_RECORDED`, `PREPARED`, `COMMITTED` or `ROLLED_BACK`. |
| `payload_document` | The step's facts: paths, sizes, digests, the plan and any failure. |
| `occurred_at` | When the event was recorded. |

- **Guard triggers** named `<table>_insert_guard`, `<table>_update_guard` and
  `<table>_delete_guard` refuse an update, a removal and any event that is not a legal next step
  of its change.
- **The latest event of a change is its state.** History, Undo and startup recovery read it.
- **Checkpoints** (`*_playlist_checkpoints`) record that a change's playlist edits were made and
  proved, so recovery knows whether to repeat them.

## Previews, plans and confirmations

Every change that writes a file or changes Plex starts with a preview.

1. The preview computes the exact plan and stores it (`*_plans`, `*_previews`, `*_confirmations`)
   with a confirmation id and, for short-lived ones, an expiry time (`expires_at`).
2. You confirm. The execution names the confirmation id, checks that nothing changed since the
   preview, and claims the plan (`claimed_run`), so a plan runs at most once.
3. The change is journaled. An unclaimed plan expires and is removed; a claimed plan is kept as the
   record of what its run was allowed to do.

## Derived data and change counters

Some tables only remember what was measured, so a slow measurement is not repeated:
`cover_facts`, `audio_quality_profiles`, `decode_verifications`, `lossy_origin_results`,
`file_check_memory` and `track_mood_observations`. Each row names the file's identity and the
version of the measurement. A row whose file changed, or whose version is old, is measured again;
removing such rows loses nothing but time.

Two tiny tables count changes. Triggers add one to a counter in `data_generations` whenever a
watched table changes, in the same transaction, and `saved_view_custom_generation` does the same
for custom tags. A view that remembered what it read reads again only when a counter moved.

## Keys, foreign keys and triggers

- **Foreign keys are enforced.** Every connection turns SQLite's foreign-key checks on, and a
  start after a migration checks the whole database.
- **On delete** says what a removal of the parent does: *cascade* removes the child rows, *set
  null* empties the reference, *restrict* and *no action* refuse the removal.
- **Indexes** with a `where` are partial: they cover only the rows that match, such as committed
  Applies. An index on an expression, such as a JSON field, lists the expression.
- **Other triggers** keep derived columns in step (a stale cover fact, a change counter, the
  check-up's clock) or check a value no CHECK constraint can, such as a payload's fields.

---

**[Data model and data dictionary](../data-model.md)** · Previous: [Overview](overview.md) · Next: [Scan and inventory](scan-and-inventory.md)
