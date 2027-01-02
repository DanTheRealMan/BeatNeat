# Data safety

This page describes what BeatNeat reads, what it writes, and the guarantees around every change
it makes to your music files, your Plex library and its own database. Read it to know what can
happen to your files before you run a write, or when you review or change code that writes. The
rules and settings behind each write are explained in [How BeatNeat
works](business-logic/safety-gates.md#write-transaction-backups-and-undo); what leaves your computer is
summarized in [Privacy](privacy.md).

> [!IMPORTANT]
> Scanning, inspection, fingerprinting, identification, research, Review decisions, audits,
> duplicate analysis, playback and artwork discovery never change a media file. A file changes only
> through a confirmed, verified and journaled transaction that keeps a way back, and nothing is ever
> deleted permanently as a fallback.

## Contents

- [Safety at a glance](#safety-at-a-glance)
- [What BeatNeat reads](#what-beatneat-reads)
- [What BeatNeat writes](#what-beatneat-writes)
- [What BeatNeat never does](#what-beatneat-never-does)
- [The write transaction](#the-write-transaction)
- [What a write preserves](#what-a-write-preserves)
- [Repairs of earlier writes](data-safety/repairs-of-earlier-writes.md)
- [Audio repairs and conversions](data-safety/audio-repairs-and-conversions.md)
- [Artwork](data-safety/artwork.md)
- [Duplicates](data-safety/duplicates.md)
- [Plex](data-safety/plex.md)
- [Research and curation rules](data-safety/research-and-curation-rules.md)
- [Full Auto, batches and runs](data-safety/full-auto-batches-and-runs.md)
- [The writer lease, drain and readiness](#the-writer-lease-drain-and-readiness)
- [Backups, the recovery limit and Undo](#backups-the-recovery-limit-and-undo)
- [Interrupted writes and startup recovery](#interrupted-writes-and-startup-recovery)
- [The application database](#the-application-database)
- [Providers, network and credentials](#providers-network-and-credentials)
- [Failure and change handling](#failure-and-change-handling)
- [Testing and production safety](#testing-and-production-safety)

## Safety at a glance

| Guarantee | What it means |
|---|---|
| Read-only by default | Scan, inspection, fingerprinting, identification, Review decisions, audio-integrity audits, duplicate analysis, keep assistance, playback selection, artwork discovery and every audit only read. |
| Explicit authority | Confirm a preview for each operation or allow specific steps in advance for new songs in an Inbox folder. Review approval alone never authorizes an Apply or a source removal. |
| Verified transaction | Each transaction journals its intent. A change to file contents needs a verified backup and staging copy. A move never replaces an occupied name. |
| Exactly what was planned | The execute rebuilds the preview and refuses on any difference in the files, their identity, the plan or the settings bound into the confirmation. |
| Everything else is kept | Every tag value, frame, picture and audio byte a write does not manage is compared with the source before promotion; any loss refuses the write. |
| No permanent deletion | Removals go to the Windows Recycle Bin or to a byte-verified managed recovery copy; permanent deletion is never a fallback. |
| Undo | Every committed write records what its Undo needs; with full-file backups the original bytes come back. |
| Fails closed | An ambiguous state stays `RECOVERY_REQUIRED`; nothing is guessed, and unrelated bytes are never overwritten. |
| Plex is separate | Plex changes are previewed, confirmed and journaled on their own, never change a media file, and a Plex failure never rolls back a committed file write. |
| Network choices | Music lookups are off by default. AudD needs your approval for a short excerpt. Media servers, AI and plugins have [separate permissions for library data](privacy.md#network-behavior). |

## What BeatNeat reads

- Directory entries, file size and modification time.
- Existing ID3, MP4, Vorbis comment, APEv2 and ASF tags and best-effort technical metadata.
- Bounded MP3 prefix and tail regions for the structural frame and ID3-boundary integrity checks.
- Audio through `fpcalc` when local fingerprinting is configured.
- Cached and provider responses needed to evaluate recording and release candidates.
- An image file a reviewer names as a cover, in bounded single-pass reads; it is never written.
- Audio decoded by ffmpeg into memory for audio-quality profiles, and a few kilobytes of each file's
  header; never written.
- The picture in each Library file's tags, for the cover facts (*Read cover facts*,
  `library.cover_facts.read`, scans with `cover_facts_at_scan`, and the read after a write with
  `cover_facts_at_write`, which runs after the write's own result and never delays or fails it):
  only the tag is read, never the audio; the picture is decoded in memory once for its difference
  hash and never written.
- Plex, through `GET` requests, for its audits, previews and verifications (see [Plex](data-safety/plex.md)).
- Named Plex database backups and Plex's log download, read-only (see [Plex database backups, logs
  and health](data-safety/plex.md#plex-database-backups-logs-and-health)).

## What BeatNeat writes

### Its own state

Activity shows a warning in place of an unreadable repair, picture or server entry.
A warning cannot authorize Undo. Other readable entries keep their own actions.

If Undo of a restore stops while returning ratings, Activity warns that the kept copy
may still have the other song's ratings or tags. It checks the recorded attempt for
that restore and song without contacting a server.

Just before sending a confirmed Clean to Kodi, BeatNeat records the request separately
from the reply. If the reply was lost, Continue checks which songs remain without
sending Clean again.

When the playlist index is busy, BeatNeat can keep change notices in a separate
`.playlist-index.pending.sqlite3` cache beside it. Other windows use these notices to
read the changed playlists again. The notices contain path keys and change markers.

Application-owned state lives in versioned user application directories, never in music folders.
The [data model and data dictionary](data-model.md) describes every table and column:

- SQLite inventory, scan roots, durable jobs, settings, provider cache, normalized fingerprints,
  immutable identification runs, provider work and results, candidates, evidence, current decisions
  and immutable Review decision snapshots.
- Packaged Alembic schema migrations.
- Structured rotating application logs with recursive secret-key redaction.
- Append-only artwork, file and bounded batch transaction events used by recovery, History and Undo,
  and the other append-only journals listed in [Append-only journals](#append-only-journals).
- Truncated-frame repair receipts (`audio_repair_receipts`): operation, path, removed bytes, before
  and after size and SHA-256, the backup path when a full-file backup was kept, and the Undo time.
- Audio-quality profiles (`audio_quality_profiles`): one row per analysed file (path, size,
  modification time, analysis version, status and the measured profile as JSON of at most 64 KiB).
- Remembered Duplicates checks (`file_check_memory`): what a Duplicates comparison measured
  from a file (its whole-file and audio-payload SHA-256, an `fpcalc` fingerprint, the bounded
  structural integrity verdict, and since 0.8.61 whether it holds a video track and the video
  codecs), one row per file and kind with the path, size and modification
  time it was measured from. Derived data: a later comparison reuses a row only while the file
  still has that identity, a changed file is measured again; removal preview and execute never
  read it. Stored only by a process that may write the database (not a read-only window, Safe
  Mode or a server whose writes are not accepted), never as a failure, and never by touching a
  media file; the comparison works without it wherever it runs.
- Change generations (`data_generations`): one counter per kind of change, bumped by
  triggers in the writer's own transaction; caches read them to know whether anything changed.
  Counts only.
- Audit reports: each is a new file under `<data>/reports/`, created exclusively (`open("x")`, never
  over an existing file).
- Library statistics snapshots (`library_statistics_snapshots`): aggregate counts of the Library
  (tracks, albums, artists, formats, genres, decades, identification, covers, proposals,
  duplicates) and of the changes applied, taken by the process that holds the writer lease (a
  daily snapshot, after a completed scan, after a burst of applied changes, on request) and thinned
  by `library_statistics_retention`. They hold counts (grouped by format, genre name or year), no
  file path, title or artist, stay in the local database, and no write, recovery or Undo reads
  them; a process that does not hold the writer lease never writes one. The downgrade of
  `0082_library_statistics_snapshots` refuses while the table holds rows (it would discard the
  statistics history) and drops it only when it is empty.
- Analytics (with Home's library health): read-only. Its figures are bounded `SELECT`s
  in one read transaction (`application/library_analytics.compute_metrics`, rolled back after
  reading); `analytics.metrics`, `analytics.catalog` and `analytics.tracks` are read-only on every
  interface, and a drill-down only filters the Library's listing. Analytics writes no media file,
  tag, journal or setting; its only file output is an export the user saves (a CSV or PNG file at
  the path chosen in a save dialog; it never replaces a file without the dialog's confirmation).
- The identification state. A write's projection keeps the track's
  `identification_state` (`identified` after the Apply of an approval, the state it found
  otherwise) while it still resets the fingerprint, the current research run and the Review row for
  the new bytes; no history row, decision or journal entry changes. The repair of the states earlier
  writes reset (`library.identification.repair.preview` / `.execute`) writes only
  `inventory_records.identification_state`, `identified_at` and `pipeline_updated_at` of rows still
  `not_started` with no current research run, no candidates and the previewed fingerprint, plus an
  Activity STARTED/COMPLETED pair (kind `research`) in the same database transaction. It reads no
  media file, derives each state from immutable decisions and research runs, refuses any change
  since its preview, and a second run changes nothing. Its effect is a projection: any later
  research or write sets the state again.
- Cover facts (`cover_facts`, migration `0083_cover_facts`): per inventory record, what its file's
  embedded picture is: width and height from the image header, bytes, type, the SHA-256 of the
  picture's bytes and its 64-bit difference hash, the file's size and modification time it was read
  from, whether a read or a scan recorded it and when (UTC). No picture bytes, no file name and no
  tag value are stored; a row counts only while the file's size and modification time match the
  inventory's: when they change, a trigger keeps the row but marks it stale (`stale_at`, migration
  `0084_change_generations`) instead of deleting it; every reader keeps only current rows, and the
  stale ones are counted apart and read again (after a write, or by *Read cover facts*).
  The read never stores a file that changed while it was read, waits between files while a media
  write runs in its process, and writes only these rows (and one Activity outcome per read).
  Derived data: no write, recovery or Undo reads it, and the downgrade of the migration drops the
  table and its trigger.

#### Compressed stored documents

The largest records of the database are stored compressed, losslessly, and each fingerprint once
(`db/compressed_text`; setting `database_compression`, on by default; migration
`0091_compressed_documents`):

- **What.** The file and artwork transaction journals' payloads, provider results, the provider
  cache, fingerprints, a file's own fingerprint copy, and the review and artwork execution
  snapshots. A value longer than 512 bytes of UTF-8 is stored as a BLOB: the marker `MCZ` + format
  1 and its zlib stream (standard library); shorter values, values that would not shrink and every
  value written while the setting is off stay plain text. Old and new rows read the same way.
- **Byte for byte.** A read returns exactly the stored text: the same characters, key order and
  spacing. zlib's Adler-32 checksum verifies every read; a BLOB without the marker or one that does
  not decompress is refused with an error, never guessed at. Receipts, exports, **Copy as text**,
  reports, backups, the operation journal and the MCP results are unchanged.
- **The journals stay append-only.** A journal's compressed payload lives in `payload_compressed`
  with `payload_document` NULL (the old CHECK constraint passes it unchanged), exactly one of the
  two set; a compressed insert passes the same JSON shape test on its decoded text. The UPDATE
  guards of the transaction journals and the execution snapshots allow one change only: the text
  moved into compressed storage (or back), with every other column unchanged and the decoded text
  byte-identical. The lookup fields the JSON expression indexes read are copied into indexed
  columns a trigger keeps equal to the payload.
- **Fingerprints once.** `inventory_records.fingerprint` is NULL with `fingerprint_shared` = 1 only
  where the file's current fingerprint row holds exactly the same text; a write that stores the
  row's own fingerprint again or clears its current fingerprint row clears the flag.
- **The conversion** (`maintenance.database.compress.execute`, the desktop's Make the database
  smaller…) runs in short chunks. Each value is compressed, decoded and compared with the original
  in memory, written only where the row still holds exactly that text (a concurrent change is
  never overwritten), then read back and compared again before its chunk commits. A mismatch stops
  the run with nothing of that chunk written. Pause, Cancel and a drain end it between chunks; it is
  idempotent, so a repeated or resumed run converts only what is left.
- **The file shrinks only through a verified copy, made while nothing writes** (0.8.36): Make the
  database smaller… and `maintenance.database.compact` with `at_next_start` schedule a compaction
  that the next start applies before it opens the database, only while no other connection of
  any process has the file open (SQLite's exclusive lock, held until the swap, so nothing written
  before the restart is missing from the copy): `VACUUM INTO` beside the database after a
  free-space check (one smaller copy), then `PRAGMA quick_check`, the same schema revision and the
  same row count in every table, then two renames: the current file becomes
  `inventory-before-compaction-<time>.sqlite3`, unchanged, and the copy takes its place. A failed
  rename puts the current file back; a copy that fails its check is removed and the database kept.
  A plain copy (`maintenance.database.compact` with `destination`, then
  `maintenance.database.restore`) still works, but what is written after that copy is lost when
  the restore replaces the database.
- **Plain SQLite checks the file.** Since migration 0094 (0.8.36) no CHECK constraint, index or
  view calls an application function: the file journal's application test
  (`mp3_cleaner_file_payload_valid`, the payload's fields, records and canonical manifest) runs in
  its insert trigger `trg_file_event_payload_valid`, after every plain-SQL condition, as it ran in
  the CHECK. So `PRAGMA quick_check`, `PRAGMA integrity_check`, `VACUUM INTO` and the sqlite3 tool
  work without BeatNeat, and on a read-write connection they evaluate every CHECK constraint (a
  read-only connection skips the CHECKs). Writing a journal row needs the application's functions
  (`db.engine.register_sqlite_validation_functions`), which its triggers call. Reading a compressed value's text needs the SQL function
  `mp3_cleaner_document` (`db.compressed_text.register_sql_function`); a journal payload is
  `COALESCE(payload_document, mp3_cleaner_document(payload_compressed))`.
- **The downgrade** of migration 0091 decompresses every value and restores every shared
  fingerprint first (a count proves no compressed value is left, or the downgrade stops), then
  gives each table back its exact original text. Since 0.8.36 each journal is rebuilt once (created
  with its original text, every row copied with its payload decoded, its indexes and triggers
  created again, then `PRAGMA quick_check` tests every row against the original CHECK); before,
  SQLite rewrote a journal once for every column it removed. It writes every value back as text in
  one transaction: about 20 minutes and a 16 GB write-ahead log on production's 11.45 GB copy
  (the file grows back to 22.9 GB; 34 minutes on a converted 21 GB copy before 0.8.36). After a
  conversion, restoring the backup taken before it is the quicker way back to an earlier
  version.

### Media files

A media file (MP3, M4A, FLAC, Ogg Vorbis, APE, MP2 or WMA) changes only through the transaction
services:

- a confirmed Apply of one approved proposal, or one confirmed set of separately approved
  proposals written in transactions of up to 256 files;
- the opt-in Full Auto workflow (`full_auto_processing_enabled`, off by default), which applies only
  evidence-tier-approved changes;
- an [Inbox check](user-guide/review-and-apply.md#inbox-folders) under permission granted in the desktop app for that folder. Each write rechecks permission and keeps a verified copy for Undo.
- a confirmed or Full Auto truncated-final-frame repair;
- the confirmed repairs, rewrites and conversions described on this page: the [repairs of earlier
  writes](data-safety/repairs-of-earlier-writes.md), the artist-name unification, the stale-frames rewrite, the
  [audio repairs and conversions](data-safety/audio-repairs-and-conversions.md) and the tag carries of a
  duplicates removal.

Explicit Apply may also create operation-unique verified backups under the configured backup root
and same-filesystem staging and safety files that are removed after a terminal transaction. A
standardized move may create the confirmed destination and retire the original path only after exact
path authorization. The desktop asks once: its one write confirmation lists the rename or move as a
row of the change table, beside the tag changes, and its write button authorizes the target
promotion and the source removal together; it can store an opt-in immediate-Apply preference.

Automation always requires the exact second confirmation identifier. Keep-current mode preserves the
source path.

[Rename whole library](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
always asks for confirmation. It uses the saved naming pattern and the songs from
the preview. Filtering the pages never grants permission to add or drop songs.
Either copy choice consumes the same preview. The preview checks file details
without a full read of each song. For an eligible move, BeatNeat holds the files,
checks their identities again and reads them once to record their hashes before
moving them. A changed album needs a new preview. Undo checks the recorded hashes
and the original destinations before returning an album. Without a copy, Undo
cannot replace lost or damaged bytes. The command for selected songs keeps its
existing backups.

Before either route, Rename checks each destination against the album's Library
folder and rejects unsafe names. A stopped move or Undo in
[Recovery attention](user-guide/activity-undo-and-recovery.md#recovery-attention)
can be closed permanently after you check the files. BeatNeat checks the locations
again and records your decision for that album. The decision leaves every file in
place and grants no authority to retry the move.

The opt-in lyrics lookup writes media only after confirmation. An album or Library lyrics
batch binds every new tag and optional synced file to the preview. The confirmed batch keeps
verified backups of every source and preserves its audio and other tags. If a write fails, the
transaction restores completed members or preserves their evidence for recovery. Batch Undo checks
current file and synced-file identities before restoring the originals.

CSV tag imports match only the Library's exact recorded paths or track IDs. Preview lists every
ready tag change and the reason for each refusal. Apply uses the preview's single-use confirmation,
checks every selected source again and keeps verified backups. One Undo restores the confirmed
batch. [Import tags from CSV](user-guide/scanning-and-the-library.md#import-tags-from-csv).

### Removals

BeatNeat sends confirmed removals to its verified recovery folder by default. This covers
Library, Review, Albums, Look-alikes, Duplicates, Unreadable files, orphaned companions and
quarantined folder images. **Settings > Backups and recovery > Backups and Undo > Where removed local files go** can
send local files to the Windows Recycle Bin. Mapped drives and UNC shares always use managed
recovery. Permanent deletion is never a fallback.

Choose a recovery folder outside your library before the first managed removal. Setup can offer a
folder at the root of the affected library volume and show its free space and the capacity rule.
The app saves that location only after you choose it. Recovery capacity is checked for the files
and verified backups in the plan. Existing retention and backup cleanup rules still apply.

Use **Undo** in History to restore a verified managed batch, including after reopening the app.
Undo verifies the recovery copy and refuses a path that another file now occupies. Files already
in the Windows Recycle Bin stay there and are restored using Windows.

Windows needs the original name so **Restore** can put a song or folder picture back in its
folder. BeatNeat holds the file open while Windows moves it and checks the result. If another
program changes the name during that call, Windows could take a different file. If BeatNeat
cannot confirm removal, check the named file in both the folder and the Recycle Bin before
trying again.

Fingerprint look-alikes (Tools, or Duplicates › More) marks no copy by itself, and one copy of a
group always stays. **Remove** plans from the copies the page showed: a group that changed since is
left out as a whole, with the reason. After the confirmation, each removal revalidates the current
regular-file size, nanosecond mtime and algorithm-2 fingerprint-group membership, and that the copy
that stays for it (`kept_path`) is still in the group, before the move. A managed removal records the verified copy's path and
SHA-256 before retiring the exact source file. A restart can finish an interrupted receipt when
the original path is vacant and the recovery copy still matches. The app updates only the removed
file's inventory record.

**Unreadable files with a readable copy** (`library.unreadable.recycle.preview` / `.execute` and
the desktop's Unreadable files list). A file whose audio cannot be read (a recorded
fingerprint failure kind) is removed only when another current file of the same artist and title
has a ready fingerprint, its file name does not name another song than its tags, no copy in the
mirror folders decodes better (then its audio is replaced instead), and nothing changed since the
preview (the confirmation binds the file's and the copy's size and time, the planned Plex carry and
the settings). The removal goes through `library.delete` (Recycle Bin or verified managed recovery,
never permanent); its Plex rating, plays, collections and labels are carried to the copy first and
journaled (`duplicate_user_data_events`), a carry that fails under `carry_or_refuse` keeps the file,
and `library.recovery.restore` brings the file back and undoes the carry.

**The Undo of a restore** (`library.recovery.restore.undo.preview` / `.execute`) sends restored
songs back to managed recovery through the same Library removal: durable intent, verified copy,
then the move. It proves from the journals which songs and carries the restore changed, and
compares every restored file whole (size and SHA-256) with the copy that was restored. It refuses
a song when:

- it changed, or was removed or restored again since;
- its kept copy is missing or the same file on disk, so the song could be the only copy;
- the kept copy isn't proven to be the recording the removal kept;
- its playlist lines, ratings, tags or Plex data can't be given back exactly;
- Plex holds a rating, plays or tags of the song that are newer than the restore and can't go to
  the kept copy.

**The kept copy is read, not assumed.** Its name, size and date prove nothing. One of these must
hold:

1. The whole file is one the journals know, or came from it only through BeatNeat's own writes.
2. Its audio (without tags) is the audio the removal recorded, or the audio of the song itself.
3. The removal recorded no audio, and both files are the same recording from start to end:
   - every part of about five seconds of their acoustic fingerprints matches;
   - their lengths and channels agree, and their titles name the same version (such as Live, Clean
     or a remix);
   - the kept copy isn't damaged.

If the removal recorded an audio identity and the file has another one, no fingerprint overrules
it. An APEv2 or Lyrics3 tag that another program put behind an MP3's audio isn't audio and doesn't
count. The reason says *another recording* only when the fingerprints show one. Otherwise it says
that the copy can't be proven.

**When a step fails**, the files and the journal decide what happens next:

- Every song that shares the ratings or tags is at its path: the kept copy gives back what it got.
  Songs that share them leave together: one that already left is restored first.
- A song left, but its record isn't finished: the kept copy keeps everything, the Undo stops, and
  the next start finishes the move.
- A song can't be put back: the kept copy keeps everything, and the result names the song.

**A playlist that another program saved in the meantime** never blocks the next start, after any
interrupted removal or restore of a song:

- BeatNeat proves the song's file and the recovery copy, then finishes the record.
- The playlist stays as the other program saved it. The other playlists of the change are finished.
- The record names the playlist (`playlists_left`), and so does the Undo's review.
- Restoring such a removal leaves that playlist alone. The others get their lines back.

**Undo checks each playlist before changing it.**

- After a switch to a kept copy, Undo changes a playlist only if it is exactly as BeatNeat
  left it or BeatNeat can account for every later change. Otherwise the whole file stays as it
  is. Open the named playlist in your playlist editor to choose which copy to play.
- When Undo moves a file back, every entry for the path that goes away follows the file.
- A line taken out of a playlist goes between the same two songs again. When they are apart, it goes
  beside the nearest one, and the result asks you to check its place.
- When another program saved the playlist since, the result says so. That version goes to the recovery
  folder before the Undo changes the playlist, and Activity lists it with its own Undo. If it can't
  be kept there, the playlist stays as it is.
- A playlist without any such line or neighbor stays as it is and is named. So does one that was
  renamed or deleted. The song and the other playlists go back.

**A song that another program saves while BeatNeat converts or levels it** stays as that program
saved it. The conversion of that song ends without it, its hidden files go, and the rest of the run
goes on. Only what no start can settle, such as a file that can't be read, is listed as interrupted,
with where its files are and what you can do.

Anything else that can't be proven stays open, for example a changed recovery copy. The result and
the next review then say where the song's recovery copy is.

The same goes for a Rename, a change of tags and a conversion, and for their Undo:

- The songs end on one side, with their new names or with the old ones, and the other playlists
  follow them.
- The saved playlist stays. **Activity** names it, with BeatNeat's copy of the old version.
- A change of the playlist's own order ends too, and you can arrange the playlist again.
- Entries that BeatNeat 0.9.9 or 0.9.10 left open for this reason end at the next start.

So a rating, a play or a tag is never taken from the only copy that can still hold it. After a
power cut, each song is either in the Library or in recovery, and its journal says which. A new
preview continues with the songs left and never gives a rating or play twice. If the power went
while Plex was taking a rating or plays, BeatNeat can't tell which of them arrived, and the song
stays.

### Plex changes

Plex operations change only Plex (fields and their locks, the album and artist hierarchy, posters,
playlist entries, ratings and plays), each after its own preview and confirmation, and never a media
file. See [Plex](data-safety/plex.md).

### The synthetic UAT sandbox

The explicit developer `seed-uat` command is separate from normal application state. It creates only
a new absolute `beatneat-uat-` sandbox, one generated synthetic fixture, deterministic offline
provider evidence and an exact evidence marker. It records a Review proposal but deliberately
creates no Review approval, execution snapshot or transaction event. `launch-uat` requires that
completed marker and uses only the sandbox's versioned application paths.

### The Assistant

The Assistant side panel has read + propose authority, enforced in code
(`application/assistant_tools.py`):

- it calls only an allow-list of read-only catalogue operations (`ASSISTANT_READ_OPERATIONS`:
  none writes media, the database or settings, uses the network or controls the server, and none
  is a `*.preview` or `*.execute`); any other operation is refused before it reaches the service,
  and a test refuses every write operation of the catalogue;
- its only way to change anything is the propose path, and that is an offer: it names exact
  tracks (at most 250) for the window's normal Deep Research, the window shows the offer, and the
  research starts only when the user clicks Start Deep Research (checked again at the click). The
  research writes its results to the database like any research, and its proposals wait in
  Review; the Assistant never starts research, approves, applies, undoes, removes, syncs Plex or
  changes a setting;
- no tool takes a file path: tracks and albums are named by references the window hands out.

Every change it leads to still passes Review and Apply, with their backup, verification, journal
and Undo.

## What BeatNeat never does

- It does not mutate media without explicit authority: a selected Review proposal and confirmation,
  an enabled Full Auto batch with its confirmation ID, or a confirmed Repair Frames preview.
- It never replaces an occupied destination.
- It never treats Review approval alone as Apply or source-removal authorization.
- It does not permanently delete duplicate media or expose arbitrary or unreviewed bulk mutation.
- It does not create sidecar files in music folders.
- It does not upload complete audio files.
- It does not retain audio bytes read by the integrity audit.
- It does not treat metadata inspection as fingerprinting or identification.
- It does not report success when `fpcalc` or provider prerequisites are missing.

What providers receive is described in [What is sent to providers](#what-is-sent-to-providers).

## The write transaction

Every tag, cover, rename and repair write is one journaled transaction. The diagram follows a
metadata Apply; cover writes, conversions and repairs follow the same pattern with their own
journals.

```mermaid
flowchart TD
  P["Preview: plan bound to the exact source identity<br/>(manifest ID, confirmation id)"]
  C{"Confirmed, and the files<br/>and plan still identical?"}
  R0["Refused: nothing is written"]
  I["INTENT_RECORDED<br/>durable, before any file changes"]
  B["Verified backup<br/>(per the backup strategy)"]
  S["Staged copy beside the file: format proof,<br/>values read back, tag preservation check"]
  X["ABORTED or ROLLED_BACK:<br/>staged copy removed, source untouched"]
  PR["PREPARED, then PROMOTION_INTENT"]
  M["No-replacement promotion: TARGET_PROMOTED<br/>(a move adds SOURCE_REMOVAL_INTENT)"]
  V["Promoted bytes verified by size and SHA-256"]
  J["PROJECTION_INTENT, PROJECTION_UPDATED:<br/>inventory and Review projection"]
  OK["COMMITTED: listed in History, eligible for Undo"]
  RR["Startup recovery: roll forward,<br/>not promoted, or RECOVERY_REQUIRED"]
  P --> C
  C -->|no| R0
  C -->|yes| I
  I --> B
  B --> S
  S -->|any check fails| X
  S --> PR
  PR --> M
  M --> V
  V --> J
  J --> OK
  M -.->|interrupted| RR
```

### The safety contract

1. The manifest binds an approved decision, exact source identity, managed values, target, backup
   and staging paths; authorization is bound to that exact manifest ID. A Full Auto MP3 manifest may
   also bind one confirmed front cover (manifest schema 5: SHA-256, length, MIME type, description
   and provider provenance); the executor refuses any other cover before intent, writes tags and
   cover in the same staged copy, and the single receipt's Undo restores the original tags, name and
   cover.
2. Source identity and destination nonexistence are checked during planning and again at execution.
3. Durable `INTENT_RECORDED` precedes backup and staging filesystem mutation.
4. Backup and staged bytes are verified; promotion is same-filesystem and no-replacement.
5. Moving requires source-removal authorization separate from target promotion (two flags of the
   authorization the executor checks). The desktop's one confirmation names the move or rename in
   its change table and grants both; desktop users may deliberately store that authorization
   preference with **Apply Changes Immediately**; automation callers must still supply the exact
   second confirmation identifier for every plan.
6. Filesystem completion is durable but not final until the inventory and Review projection commits
   in the same SQLite transaction as its projection event.
7. Terminal commit, rollback and abort events are append-only, and database triggers reject
   malformed JSON, changed identities, uncommitted parents, competing Undo claims and illegal
   transitions.
8. Startup recovery classifies incomplete intent, promotion and removal states and fails ambiguous
   states to `RECOVERY_REQUIRED` without overwriting unrelated bytes (see [Interrupted writes and
   startup recovery](#interrupted-writes-and-startup-recovery)).
9. Undo verifies the executor-promoted identity before restoring the backup and uses a safety copy
   to compensate if durable Undo completion fails.

Promoted content and restart-safe projection and Undo eligibility are verified by exact size and
SHA-256. A destination filesystem may normalize mtime (common on SMB) without falsely failing a
byte-identical Apply, rename or Undo. Sequential artwork and metadata Undo therefore accepts a
timestamp or file-object change only when size and SHA-256 remain exact. Some network drives
change file IDs or supply none. When the ID cannot confirm which file is at a name, BeatNeat
reads the file again and compares its size and SHA-256. Different bytes stop the change.
It does so right before a step that replaces or removes a file, and after a replacement. On
such a drive some changes read a song about one and a half times as often as elsewhere.
That BeatNeat holds a song open proves nothing on such a drive. A program on the server, or in
Linux behind a WSL folder, can replace it even where Windows refuses that to other programs.
If Rename has to roll back a shared picture it just copied, a change to the picture's
modification time or its Windows creation time leaves it in place for recovery.

### When a recovery copy stays

A recovery copy can be the last full original. So BeatNeat removes it only if a lasting file
number proves, right before that, that the restored file is still there. This applies to:

- the restore of a removed song or folder picture;
- Undo of a removal waits before restoring any song if a playlist it needs is read-only.
- Undo of a lossless conversion. If its FLAC was already missing, Undo records that fact
  before restoring the verified original and its playlist entries. A FLAC moved to recovery
  by Undo still needs its verified copy on restart.
- a final frame repair and its Undo.

Otherwise the copy stays, also with **Database history only**. The result, Activity and the
window say why and where:

- this drive can't prove that the file stays unchanged;
- another program changed the file;
- the file is open in another program, or can't be read right now.

BeatNeat never removes such a copy later on its own. Once the restored file is right, you can
delete the copy yourself.

If BeatNeat stops during a restore, the next start looks at the files. It finishes the restore if
the file is back. Otherwise Activity says what to do. The recovery copy stays in both cases.

- If the file can't be read, or its folder or drive is away, the restore waits. Home says why.
  Solve that, then choose **Try again now**.
- If the recovery copy is missing or damaged, the text says where a whole hidden copy still is.

### When another program saves the file

If you copy a verified conversion into place yourself, BeatNeat identifies it as a copy.
It leaves the copy in place. Matching contents alone do not give BeatNeat ownership of it.

Finish saving in other editors before you start a change. This is what can still happen:

| Drive | What can be lost |
|---|---|
| Gives lasting file numbers | Another program's save in the instant in which BeatNeat exchanges the files. The original as well, if a program on the server, Linux or macOS saves over the restored file in the very instant in which its recovery copy goes. |
| Gives none | Another program's save while BeatNeat reads the song for the last time. On a slow drive that can take seconds. No restore or repair loses an original, because the recovery copy stays. |

BeatNeat looks at the name once more after it has read the file, right before it removes, moves or
replaces anything. If another program has saved there by then, its file stays. The message says so,
and says where the version from before is.

**Full file backup** keeps the original in the recovery folder. With **Database history**, Apply
can release a temporary copy only after proving it can restore the original from saved tags
and unchanged audio. Apply keeps copies for approved covers and files it cannot rebuild.

Before releasing a copy, BeatNeat checks the file it wrote. If another program saved over it,
the original stays. If the save came before the Library update, the message may only say the
file changed. Look in the recovery folder.

If a tag or cover change has to wait for a file, BeatNeat checks both the song and the prepared
copy again before replacing anything. When a song moves or a folder picture goes to managed
recovery, BeatNeat holds the verified copy open while removing the original.

For Rename and other moves of a verified file, Windows uses the open file handle. On Linux and
macOS BeatNeat first tries a rename that refuses an occupied name. If the drive lacks that
feature, BeatNeat tries a hard link. It verifies both names against the file it opened and checks
the bytes and the new name again while retiring the old name in a private folder. A drive that
supports neither method keeps the original in place. If another program changes a file between
these checks, both names may remain. Check both files before trying again.

For an in-place write, BeatNeat replaces the song in one step. Its name stays in place
throughout the change. Windows blocks writes while BeatNeat checks the open files. It may
need to close them just before replacement. A save in those last milliseconds can still
be lost, even on Windows. Finish saving in other editors before starting Apply or Undo.

If another file appears immediately after replacement, BeatNeat reports the conflict.
Check the song and its backup before trying again. On Windows, BeatNeat keeps the
creation date and the Hidden mark when the drive allows it. The new file can inherit the
folder's access rules.
Extra data streams, including a download mark, may be lost.

### Format-specific verification

Metadata and artwork staging uses format-specific proof. The shared format registry gives the
desktop, MCP, HTTP API, CLI, bulk and Full Auto the same fail-closed behavior.

| Format | What must stay exact across staging |
|---|---|
| MP3 | an actual MPEG Layer III frame after any ID3v2 header, before and after staging |
| M4A / audio MP4 | AAC or ALAC, and the SHA-256 digest of every ISO-BMFF `mdat` payload |
| FLAC | a digest of STREAMINFO and every frame byte, and a valid first frame |
| Ogg Vorbis | a digest of every packet but the comment packet, with the audio granule positions and every page CRC |
| APE | a digest of every byte from the `MAC ` descriptor to the APEv2 tag (an ID3v1 trailer is kept in place) |
| WMA | a digest of the stream and file properties and every byte from the Data Object on (an audio stream is required) |
| MP2 | the MP3 payload digest, with a Layer II or III frame required |

An AAC/ADTS or other codec stored under an `.mp3` filename is rejected without promotion, and raw
AAC is not treated as a writable M4A container. Malformed legacy ID3 parser and writer failures are
contained inside the disposable staged copy and reported as an integrity or tag problem; the source
is not modified.

### Rehearsal: a plan is only what the writer can write and read back

- The planner and the ID3 writer apply one rule (`exact_frame_refusal`): a value list is planned
  only when some ID3 encoding, in the tag version the writer saves, stores it so that it reads back
  exactly. Anything else stays as it is and is named in `not_repaired`.
- Before a repair, a release-identity repair or an artist-name unification binds a file, its preview
  rehearses the tag write in memory (`rehearse_tag_writes`, on by default): the writer's own changes
  are applied to a copy of the file's ID3v2 tag held in memory, saved and parsed back, and the
  staged copy's tag checks run on the result. The rehearsal reads the file and writes nothing
  anywhere.
- The same rehearsal guards a single Apply and Full Auto. A write it predicts the writer would
  refuse is refused before a durable intent, a backup copy or a staged copy exists:
  `review.apply.execute` answers 409 `write_refused`, the desktop refuses before its confirmation,
  and Full Auto leaves the track `write_refused` before any cover, tag or name changes.
- 0.8.62: a Bulk Apply preview (the desktop's and `review.apply.bulk_preview`) runs the same
  rehearsal for every member that needs no repair first, with the saved `content_mismatch_files`
  choice; a member repaired first is rehearsed after its repair. It catches the writer refusals it
  can predict (for example MPEG Layer II audio under an .mp3 name) and leaves that file out with
  the writer's words, so the batch can proceed. The writer checks each file again before writing
  it. If the batch stops, the journal records which verified writes stayed and which need recovery.
- 0.8.63: the desktop and `review.apply.bulk_preview` give each member one verdict in one order:
  every path the write creates, the field write policies, then the rehearsal. The automation
  preview also leaves out a member whose change no longer matches its approval
  (`approval_mismatch`), as the desktop does. A member whose exact change cannot be built (its
  file gone or unreadable, a path it cannot keep, its approval or library root no longer there)
  is left out on both routes with the same plain reason; the automation preview names its kind
  (`source_missing`, `filesystem`, a path reason, or `not_buildable`).
- 0.8.63: a repair Apply runs first checks the bytes it opens before it makes a backup or a
  staged copy. The first repair checks for the confirmed bytes; each later repair checks for the
  previous one's verified result. Other bytes leave that file out with the reason, with any of
  its repairs put back, as for any refused repair; the rest of the batch goes on.
- 0.8.63: after a batch's repairs, both routes build the confirmed members again without the
  preview's filtering. A member that would now be left out, or whose exact write differs, stops
  the batch before any tag is written; it is named by its path inside the library. Each repaired
  member is rehearsed once, on its repaired bytes. "Bulk Apply wrote nothing" means every repair
  was put back; "No tags were written" says which repair could not be, for Undo in Activity.
- 0.8.63: after the repairs (Bulk Apply and the single Apply, both routes), the playlist problems
  found again must be the ones the confirmation acknowledged with Leave these playlists
  unchanged, compared by path and reason. The exact manifests bind every planned playlist edit,
  but a library folder the search can no longer look in changes no manifest. A new problem, or
  one no longer found, refuses the Apply before any tag or path write, with every repair put
  back.
- 0.8.64: a repair that its step recorded before the step stopped with an error is put back too.
  That is the trim's receipt, or the journal entry of a lossless repair or conversion once the
  original was bound to recovery. Each step runs under its own token, by which Apply finds that
  record. A trim whose receipt cannot be recorded is put back at once.
- 0.8.64: after a put-back, Apply reads the file before it speaks. "Every repair of the file was
  put back" appears only when the confirmed bytes are at its name. Otherwise the message says what
  is there (the repaired file, no file, or a file that is neither) and what could not be put back,
  for Undo in Activity. A write that stopped and whose repair stayed never reads "Nothing was
  written". When the original bytes are back but recording an Undo failed, the message says the
  file is back as it was, then what could not be recorded (one track, Bulk Apply and the
  desktop).
- 0.8.64: every put-back after the repairs reads the files the same way: a refusal of the rebuilt
  write, a batch left with too few files, Album mode and a write that stopped. A batch says
  "wrote nothing" or "Every repair was put back" only when every file is back as it was, the
  members left out earlier included (`RepairBatch.unrestored`). The desktop shows a refusal
  whose file is not back whole, never shortened under "Nothing was written". A Cancel during the
  repairs, a later refusal of the batch and a tag write that stops after the repairs say each
  such file by name, with what is at its name and its Undo: a member left out earlier, or the
  file whose repairs were under way at the Cancel (read after its put-back). A cancelled result
  counts as a change and lists them (`not_put_back`, each with its open repairs and their Undo);
  a file whose bytes are back but whose Undo was not recorded is listed apart
  (`undo_not_recorded`) and is no change. "Nothing was repaired" never stands beside a put-back
  that failed. A stopped write keeps its own error, type and fields, with the new words: a
  `BulkMetadataMutationError` still carries `recovery_required`, `files_restored`,
  `operation_id` and its member indexes. The desktop's unexpected rebuild error names them too.
- 0.8.64: a trim neither recorded nor put back raises with its before and after bytes and its
  verified backup (`UnrecordedTrimError`); the refusal names that copy, as Activity has nothing
  to undo. It says to copy it back over the file only while the trimmed file is at its name (to
  the name when no file is). When another file, or one that cannot be read, took the name, it
  names both places and says to keep both: the original goes to a free name.
- 0.8.64: each copy a put-back parks in recovery (a repaired or converted file, a leftover staged
  copy) is counted as it is made, even when recording its Undo fails afterwards: the Apply's
  `PARKED` reservation part, kept whatever becomes of the write, or a reservation of its own
  outside an Apply. The room held in advance for a conversion's put-back stays only when nothing
  was counted that way. A Bulk Apply whose conversions were all put back holds only its rebuilt
  write's tag backups. An Apply refused before any change (one track or Bulk Apply, with or
  without repairs or conversions) gives back every reservation its checks took. A conversion
  keeps its original's room only once its journal's events show the original reached recovery:
  an event after the move, a `FAILED` naming the recovery copy it was copied back from (the copy
  stays), or a proven copy at the path its `STAGED` event bound; never from its state alone.
  Each conversion that never moved its original (refused before its step started, by its own
  checks, or never reached) gives its own share back once, sized by the confirmed source
  (`ApplyReservation.release_share`), whatever the batch's other conversions did. The file an
  Undo's incomplete rollback leaves in recovery (`rollback_path`) is counted as a parked copy.
- 0.8.64: a lossless repair clears the stored integrity verdict with its new facts; when the new
  audit fails, Apply says it could not check the repaired file instead of quoting the verdict on
  the bytes before the repair.
- 0.8.64: an Undo that puts an original back at an empty name (stopped before the new file took
  it) registers it from the Library's own snapshot, so the record's decisions stay, only when that
  snapshot is the original's own: the size and time the journal started from, or the record's
  own snapshot, journaled then too (a file touched after its scan keeps its bytes but not its
  time). A record of another file at the name (one put there and scanned meanwhile) is read
  again instead, so that file's approval never carries over to the original. A conversion
  records that it keeps decisions from its first journal event; its Undo that finds the original
  already back keeps the record when it is the file at the name, moves it from the original's
  own snapshot otherwise, and reads the file again only when the record is another file's.
- 0.8.64: a trim's Undo is recorded as soon as the original bytes are back; one whose file
  already has them is recorded as undone. A lossless repair's or conversion's Undo whose Library
  update fails afterwards is still Undone, because the original is back. One whose Undone record
  cannot be written says so and names any copy it parked; the entry stays open, and its next Undo
  finds the original in place and records it. Its result says `restored` and counts as a media
  change.

### One failing file never fails a batch

- At execute, a value refused for one file leaves out every other file whose plan writes the same
  value (`isolate_failure_class`, on by default): each is reported, none is written, and the
  remaining files are written in the next round.
- `IsolatedMetadataWriter` records each file's decision and execution snapshot in its own
  transaction. A file whose decision or snapshot is refused (`decision_refused`), that changed since
  it was planned (`changed_since_preview`) or whose identity cannot be read (`source_unreadable`) is
  left out and never written; the others are written and the run reports them.
- A file whose manifest refuses its path (an unsafe kept name, or a path too long to keep that no
  planner renamed) is left out on its own (`unsafe_path`); the batch is written without it, so
  such a `ValueError` never stops a whole run (a genre repair, for example).
- With database history, Review can release a temporary copy at any selection size
  for a song without a cover change after recording the
  old tag bytes and proving that they reproduce the original with the unchanged song bytes.
  Undo checks the current file and recreates the exact backup in a free slot. The journal
  supplies both hashes, sizes and paths. A change history cannot authorize a write.
  An original stays if reconstruction cannot be proved. A song getting an approved cover
  keeps both its original and the tagged copy made before embedding the picture. Undo
  checks both transactions. Raising a limit for one confirmed run never removes older backups.
- Bulk Apply writes up to 256 approved files per transaction. Completed files stay written
  when their individual changes can be undone. A batch that needs a shared Undo puts its writes
  back. A selection whose path cannot be kept is left out of the plan (`refused`).
- Before the confirmation, Review leaves out a file whose exact change no longer matches its
  approval, and names it with the reason. Before the batch records anything, every member's
  approval and confirmed snapshot are checked again. A batch with a refused member writes
  nothing, and the message names every refused file.
- A file the batch wrote and then put back keeps its approval. Its Review state (identification,
  fingerprint and the approved proposal) is restored once its bytes are verified again, so the
  same files can be applied again. A file whose state cannot be restored is named: approve it
  again.
- A stopped Apply records why, in plain words. The batch journal's compensation events keep
  `error_message`, `error_reason`, `failed_member_name` (the file's path inside the library) and
  `failed_member_position`. A file write's `failure` keeps `message` and `reason`, and full paths
  are shortened to names. The Activity row, Recent jobs and the Apply banner show the same
  sentence: which file of how many, why, what was put back and what to do next. The banner's
  Show in Review selects exactly the files the sentence names.

### Paths a write creates

Undo checks the whole Rename together. If a file or backup changed, or the old name is
already in use, the refusal names the affected file. Other members of the same Rename
keep their current names.

Every path a write creates is bounded and checked before the write starts.

- Every copy a write derives from a file's name (its staged copy, an Undo's, a cover write's, a
  rename's or a conversion's, and the rollback, restore and temporary copies) keeps exactly its
  usual name when that name is within 255 UTF-8 bytes, 255 UTF-16 units and 259 characters beside
  its folder. Otherwise it gets a shortened stem with the full operation id, marker and extension,
  so the name still binds the exact operation; a manifest whose staged name was shortened binds that
  in its identity.
- Validation and recovery accept both the bounded and the unshortened name (both functions of the
  same id), so a copy an earlier version left is still found and classified. What recovery may
  remove does not change: only the operation's own copy, re-verified through its open handle.
- A file whose target, staged copy, backup, or rollback or Undo copies would exceed a limit is
  refused in the preview, left out of a batch round before it starts, and refused by the executors
  before any intent, so it cannot roll back a batch.
- A failed removal of an operation's own copy never replaces the original error or skips the
  rollback record.
- Kept paths (`over_long_paths`). A path a write keeps is judged on safety (no forbidden
  character, reserved name, trailing dot or space, part over 255 UTF-16 units, hidden file name),
  never on the renderer's spelling, and must be within 240 UTF-16 units below the library root (or
  the stricter `path_length_limit`). A kept path that is too long is renamed to fit in the same
  transaction (`shorten`, the default: the standard name, shortened; its backup, verification,
  journal, Undo, playlist carry and Plex resync are the write's) or the file is refused (`skip`).
  A current path is never refused by its length when a rename makes it shorter. The duplicates
  removal and the user-data restore never rename the copy they keep (its path is bound into the
  confirmation as the removed copies' successor): such a group is refused until its name is
  shortened by Rename.
- The failure detail that the journal and results carry records only the write's own paths and the
  system's bounded message (no other file name, no URL).

### Retrying after a failed attempt

Failed or cancelled pre-execution attempts do not permanently strand an approval. Immutable
execution snapshots are keyed by exact manifest ID, so a refreshed source or target plan can bind a
new snapshot; the single-use committed-Apply constraint still prevents an approval from changing
media twice.

- A file Apply whose latest durable state is `ABORTED`, `ROLLED_BACK` or `RECOVERED_NOT_PROMOTED`
  may retry the same approval; a live, committed or recovery-required operation still blocks reuse.
- A fully compensated retry may reuse its deterministic backup only when that backup is the sole
  slot entry and exactly matches the reviewed source size and SHA-256. Empty slots can be completed;
  extra, mismatched, linked or reparse-backed contents are refused.
- ID3 staging and filesystem failures are reported with a bounded actionable category while the
  transaction evidence retains its terminal state.

### Batch writes on a network share

Batch writes on a share ask the file system and the database less, with every check kept:

- The per-file "is this decision already used" check and its trigger find the decision's events
  through an index instead of reading the whole journal (migration `0064_file_apply_decision_index`,
  derived data only; the trigger's rule is unchanged).
- The reparse-point check asks one `lstat` per path component (the same refusals).
- The staged write reuses the journal's snapshot of the verified backup's tags for the preservation
  check.
- The plans and the source-identity capture read up to eight files at once, used in the files'
  order. These are reads only: every write stays serial, and every identity is re-read before the
  file's own write.

## What a write preserves

### Every value a write does not manage

Before its staged copy may be promoted, every tag and cover write compares every stored tag value it
does not manage with the source (`audio/tag_preservation.py`):

- each ID3 frame (TXXX, COMM and USLT of every language, SYLT, APIC, PRIV, UFID, POPM, PCNT, RVA2,
  GEOB, CHAP/CTOC, unknown frames, each involved-people pair);
- each Vorbis comment and FLAC block (PICTURE, APPLICATION, SEEKTABLE, CUESHEET);
- each MP4 atom value (freeform `----` atoms, atoms Mutagen cannot parse, the `udta` and `meta`
  atoms beside `ilst`);
- each APEv2 item (binary ones too) and each ASF attribute (with its language and stream).

The same values in the same order per key are required, and frames no reader can parse (found by a
raw walk of the ID3v2 tag) must not disappear. Any other difference refuses the write: nothing is
promoted, the staged copy is removed, the source is untouched, and the reason names each field. The
check applies to every writer path: single and Bulk Apply, Full Auto, the artist-name unification,
the release-id and credits repairs, lossless conversion's tag write, cover embeds, and the
truncated-frame repair, which may change no tag at all.

The only differences accepted are those that change no stored value:

| Normalization | Why |
|---|---|
| ID3 text encoding | Values are compared as text. An ID3v2.3 tag has no UTF-8, so a UTF-8 frame of a v2.4 source is written as UTF-16; any Latin-1 frame whose values an ID3v2.3 save cannot store so that they read back (an empty last value, as iTunes' sound-check comment holds in ID3v2.4) is written as UTF-16, in every write and in a credits repair's exact frames. |
| ID3v2.4 source written as ID3v2.3 | The output version. Every frame keeps its frame ID: the frames are rewritten as stored, without Mutagen's translation. A tag with a list of several separate artists (of the song or the album), a mood (`TMOO`) or musician credits (`TMCL`) keeps ID3v2.4. |
| ID3v2.3 source written as ID3v2.4 | Only for a new list of separate artists, by the [choice to change older tags](user-guide/review-and-apply.md#change-older-mp3-tags-for-the-list). TYER, TDAT and TIME become TDRC, TORY becomes TDOR, IPLS becomes TIPL, and joined MusicBrainz IDs become separate values. An empty field loses only its zero padding, which ID3v2.4 would read as more values. Every other frame stays as stored, and the original is kept. |
| APIC MIME "PNG"/"JPG" | Read as "image/png"/"image/jpeg" (Mutagen). |
| ID3v1 mirrored fields | The title, artist, album, year, track and genre of an ID3v1 trailer mirror the ID3v2 frames and are regenerated from them; the comment is kept. |
| Layout | Padding, ID3 header flags, FLAC PADDING blocks and block positions, MP4 `free` atoms and chunk offsets, APEv2 item order and read-only flag, and the ASF header object an attribute is stored in. |
| Created comment block | Its vendor string. |
| Malformed ID3 LINK frame | Its linked frame ID is not four capitals or digits: no ID3 writer can write it. |
| Merged duplicates | Mutagen merges two TXXX frames of one description, or two freeform atoms of one name, when it reads; the merged values are compared and written as one frame or atom with every value. |

Behaviors that follow from the same rule:

- Several values of a frame stay separate in an ID3v2.3 save; MusicBrainz identifiers keep Picard's
  "/"-joined form.
- RVAD, TRDA, TSIZ, EQUA, TORY and TYER/TDAT/TIME keep their frame IDs on cover writes (they are not
  translated into ID3v2.4 frames or TDRC).
- A multi-valued TCOM or TPUB frame keeps every value, and a genre frame whose first genre is the
  managed genre is kept exactly.
- The ID3v1 comment is kept. The rewrite and the check read the ID3v2 tag without the trailer and
  compare the trailer as its own items, so a trailer's comment is never stored as an ID3v2 frame
  `COMM:ID3v1 Comment:eng`.
- A cover write replaces only front-cover pictures (type 3, and type 0, where iTunes and older
  taggers store the cover) and keeps every other picture after the new one. MP4 covers carry no
  picture type, so `covr` is managed as the cover.

### Frames no reader can parse, and empty text frames

- Frames no reader can parse are written back byte for byte instead of refused: the writer hands
  each frame Mutagen would drop back as an unknown frame, which a save of the same ID3 version
  writes verbatim. The preservation check still requires each to survive, so a frame that cannot be
  kept still refuses the write.
- A text frame that holds no text (a TCOP or TCOM of only its encoding byte and a byte-order mark)
  is data the preservation check keeps. Mutagen's save skips such frames, so the ID3 writer gives
  them back to Mutagen as their stored bytes, in the rehearsal, the staged metadata copy and the
  cover rewrite. Nothing is normalized away: the check still refuses any other loss.
- In both cases only a frame of a field the write manages is replaced.

### Credits

A write sets composer, producer and publisher only when the approved values carry them.

- A value equal to what the file already reads leaves the field's frames or keys exactly as they are
  (several producers, composers or labels; the whole ID3 involved-people list).
- A changed producer replaces only the producer entries of the involved-people list (TIPL, or IPLS
  in an ID3v2.3 tag, which is written back as IPLS). Every other role/person pair keeps its text and
  position, and the staged copy is verified to hold all of them, in order, together with its
  musician credits (TMCL), before promotion.
- Earlier versions replaced the involved-people list with the producer alone. The [credits
  audit](data-safety/repairs-of-earlier-writes.md#credits-earlier-writes-dropped) finds files written that way and the evidence that can
  restore them.

### MusicBrainz identifiers

A metadata write manages the MusicBrainz identifiers only as part of its manifest
(`managed_values.musicbrainz`):

- The planned values are bound by the preview's confirmation and the immutable execution snapshot,
  written into the staged copy in the container's own keys, and read back with the same reader
  before promotion. Any difference fails the staged copy, which is removed; the source is untouched.
- Undo restores the verified backup's bytes, the old identifiers included.
- Only identifiers whose value changes are managed, so every other manifest, including manifests
  journaled by earlier versions, keeps its document and identity.
- AcoustID, MusicIP, AccurateRip and other taggers' keys are never touched.

### The journal's record of the source tags

**Tag history** (`journal_tag_before_state`, on by default) lets Apply record the source tags
it can read in its PREPARED event. Credits and fields with several values come first. The
record keeps only the SHA-256 of pictures and values longer than 2,048 characters. Its budget
is 16,384 characters of tag entries. It counts entries that do not fit as omitted.
A later audit can use old values recorded in full as evidence. For file Undo, keep
**Full file backup** (the default).

<a id="cleared-fields-0796"></a>

### Cleared fields

- Clearing a field is journaled and undoable. A values row's `clear` (date, genre, track, disc) is
  recorded in the append-only `review_decision_clears` beside the immutable decision (insert only
  the sorted subsets of the four fields; update and delete refused by triggers), and a
  durable-authority trigger refuses a file Apply whose manifest clears fields its decision did not
  record.
- The write lists the cleared frames early in the journal's before-state and keeps its verified
  recovery backup even when `backup_strategy` is `database_history` (journaled values cannot bring
  removed frames back), so `review.undo` restores every byte. A later saved cover write
  on that file keeps its intermediate backup for the same Undo. In a mixed batch this
  protection follows the affected files, including files committed before a stop.
- A renewed approval carries the original removals unless the reviewer explicitly replaces
  a choice for that field. Apply stops if the new decision cannot record the removals.
- A clear never comes with a value or a lock of the same field, and `reviewer_values_clear` =
  `refuse` turns clearing off.

### Album writes and compilation frames

The tag-preservation check has one deliberate exception, the compilation-frames rule
(`album_write_original_frames`). Under its default, `align`, a write that sets the
album (Apply, Bulk Apply, Full Auto) also manages these frames, for that file only:

| Frames | What the write does |
|---|---|
| ID3 TDOR, TORY, TXXX `originalyear` / `ORIGINALDATE`; MP4 `----:com.apple.iTunes:ORIGINALDATE` / `originalyear`; Vorbis `ORIGINALDATE` / `ORIGINALYEAR` | a frame the file already has takes the album date (the year for a year frame); none is added |
| ID3 TCMP, TXXX `compilation`; MP4 `cpil`; Vorbis `COMPILATION` / `ITUNESCOMPILATION` | removed |
| ID3 TSO2, TXXX `ALBUMARTISTSORT`; MP4 `soaa`; Vorbis `ALBUMARTISTSORT` naming Various Artists | removed (a real sort name stays) |

- A Various Artists album keeps them all, and a write that keeps the album changes none.
- The staged copy is verified to carry exactly the planned frames before promotion; every other
  value is still compared with the source.
- The plan is part of the manifest (`album_frames`, so the preview's confirmation covers it). The
  preview and the receipt list the frames before the write, the journal's before-state lists them
  early, and the verified recovery backup restores every byte on Undo.
- A dateless album write never changes original-date frames (`album_frames_without_date`): only the
  compilation flag and a "Various Artists" album-artist sort go, through the same transaction.
- `library.stale_frames.audit` only reads files.

### Reviewer values, spellings and album artists

- A reviewer's own album artist and other own values are written as given
  (`manual_value_convergence` = `write_as_given`, the default); the album convergence never moves an
  album artist to another act. Every write still goes through the Apply preview, a verified backup,
  a staged copy, the rehearsal, verification and the journal.
- An approval records the album title in the Library's majority spelling. Apply writes exactly the
  approved values (the transaction's durable authority compares them) and converges only the album
  artist, which an approval does not record.
- Credits are written in the Library's spelling only for the same act: a nickname, a diacritic or an
  alias counts only when exactly one Library act matches, the written file's own tags never count,
  and a Review lock keeps the file's spelling. Every write check is unchanged.
- A file name's credit takes the Library's or the tags' spelling only when it misses one known
  spelling by a letter.
- A write of a candidate without an album artist on a Various Artists soundtrack or compilation
  writes Various Artists.
- A candidate approval of the act's own album writes the release's credit over a raw "Various
  Artists" album artist (`album_artist_various_on_artist_album`) through the usual write path; the
  previous value is in the journal, and Undo restores it.
- Reviewer numbers on a kept album are written through the same manifest, preview binding, backup,
  verification and Undo as every other managed value. A values row whose only change is the track or
  disc numbers is written (not skipped as `no_changes_plex_synchronized`) through the same verified
  transaction, backup and Undo; the tranche's pilot read-back fails a row whose numbers the file
  does not carry instead of passing it as `already_as_decided`.
- The charity-ensemble rule (`album_choice_charity_ensemble`), the duet credit-order rule
  (`album_choice_duet_credit_order`) and the preferred spellings (`artist_name_preferred_spellings`)
  change what Apply and Full Auto write; every such write keeps the usual verified backup, Undo and
  confirmation. A preferred spelling is written library-wide only through the artist-name
  unification's preview and confirmation.

## The writer lease, drain and readiness

- Keep the database on one computer because a second computer cannot check whether a writer
  is still alive and may start recovery after 90 seconds without a heartbeat.
- When a local writer stops answering, the read-only chip and `system.activity` show its name,
  process number and last response. Wait for it to respond, especially after sleep. Closing
  that program frees writing. BeatNeat never ends it for you.
- A [terminal call](automation/servers-clients-and-runs.md#terminal-calls) that changes files or
  the library holds the same lease or sends the operation once to its verified local API writer.
  If neither is possible it stops before starting the operation. Reading can continue.
- A server writes only while it holds the writer lease **and** its startup recovery has finished.
  Recovery runs whenever the lease is taken (also late). While it runs, every write statement
  outside the recovery's own thread and every new write operation is refused (HTTP 503
  `writer_recovering`). The same refusal applies while a local writer has stopped answering.
  A second writer beside an active one gets `writer_lease_unavailable`.
- The desktop is a lease holder too. It runs its startup recovery only while it holds the lease
  (taken at start when free). With another live holder it opens read-only: every database write is
  refused by the guard before it runs, and the three changes that touch files before any database
  row (truncated-frame repair, backup pruning, Clear All) are refused before they start. It takes
  the lease later only on a change you make, recovering first with every change refused meanwhile; a
  scheduled database restore is postponed while another process holds the lease.
- **Take over writing…** drains only the automation API server whose process holds the lease (the
  connection file's and the server's own process id are checked first) and only after a
  confirmation; the window takes the lease once that process has exited, recovering first. By
  default it asks for the drain only after the server has run no operation for 2 minutes
  (`desktop_takeover_idle_seconds`), so a client's batch is not cut between its steps; a status it
  cannot read asks nothing. Its drain is cancelled from the window only when you click **Let the
  server continue** (after a timeout or a stopped wait), after the same process checks; a server
  that has started exiting refuses the cancel and exits as planned.
- **Hand writing to the server…** (0.8.59) lets go of the lease only when nothing runs or is queued
  in the window, after a confirmation. From then on every database write in the window is refused
  before it runs, and nothing in the window takes the lease again. The server takes it with
  `system.take_writing`, which never takes a live lease, and recovers first. The window checks,
  reading without writing, that the server's own process holds it; otherwise it takes the lease
  back within 30 seconds (recovering first) or names the process that took it.
- 0.9.7: the question at a click that needs writing while read-only ("Switch this window to
  writing?") is the take-over's confirmation in one box. It reads the server's status first and
  names its work, offers the take-over's idle wait or Drain now when work is in flight, and has
  **No** as its default. The drain, exit, lease and recovery checks are those of **Take over
  writing…**. The action that asked then starts again from the beginning, with all its checks
  and confirmations, and only on what was clicked (a changed selection or a closed window runs
  nothing). **Give writing back** starts the drained
  server the way the close does and then uses the same hand-over as **Hand writing to the
  server…**.
- `system.drain` refuses new writes and ends the process only once no write operation is in flight.
  A write is admitted and registered under one lock, so none can start unseen. Writes in flight are
  never interrupted; their transactions and results are unchanged.
- Opening an up-to-date database does not run the whole-database foreign-key check; a migration is
  still checked once before the database is used, and a violation still refuses it.

## Backups, the recovery limit and Undo

**Rename whole library…** asks separately whether to keep copies. Even with full backups,
eligible songs can move without a copy. Undo then needs the unchanged file at its
new path. It cannot restore missing or damaged audio. The preview lists albums that
still need copies. The diagram covers transactions that make backups.

<!-- diagram:undo-recovery:begin (generated by scripts/docs_diagrams.py) -->

```mermaid
flowchart LR
  W["A write<br/>Apply, Full Auto, a cover, a repair, a rename"]
  B["Verified backup<br/>The original copied and checked first"]
  J["Journal<br/>Every step recorded; Activity lists the change"]
  S{"Keep the backup?<br/>Settings > Backups and recovery"}
  F["Backup kept<br/>Full file backup (default) or required by the write"]
  H["Backup released<br/>Database history only. Activity keeps the record, and an Apply its old tags for Undo."]
  U["Undo in Activity<br/>Checks the file is still the one written"]
  R["Restored<br/>A verified, journaled write; marked Undone"]
  C["Interrupted by a crash<br/>Completed at the next start only if its bytes prove it; else Recovery attention"]
  W --> B
  B --> J
  J --> S
  S --> F
  S -->|"history only"| H
  F -->|"Undo"| U
  U -->|"you confirm"| R
  W -.->|"a crash"| C
```

<!-- diagram:undo-recovery:end -->

### Backup strategy and retention

- `backup_strategy` decides whether a write keeps its verified copy of the original after the
  commit. **Full file backup** (`full_file`, the default) keeps it, so file Undo stays available and
  restart-safe (`review.undo`, `review.bulk_undo`, `artwork.undo`, each repair's `.undo`,
  `audio.repair.undo`), and the credits and comment-frame audits can use it as exact evidence. Under
  **Database history only** (`database_history`) the backup is still made and verified for crash
  safety. Unless the write requires a retained backup, BeatNeat releases it after the write
  and inventory update both succeed. If another program
  [has saved over the song](#when-another-program-saves-the-file) by then, the original stays.
  Activity keeps the record and its hashes. **Tag history**
  can also keep a limited record of old values. Apply can undo a write from verified tag history.
  Other writes need a retained backup for file Undo.
- Neither value skips the backup, and both count it against the recovery limit, because the
  temporary copy needs the room during the write. A confirmed plan can already require a kept
  backup. Changing this setting never deletes a backup already kept or brings back one already
  released.
- Writes that remove frames keep their backup whatever the strategy says: [cleared
  fields](#cleared-fields) and frames-only writes (`frames_only_backup` = `retain`).
- `backup_retention_days` (30 by default) is persisted as policy metadata and used only by the
  manual dry run. Automatic backup deletion is intentionally unavailable. The dry run protects
  nonterminal, recovery-required, recent and Undo-eligible operations, rejects links and reparse
  points, shows exact files and bytes, and requires an explicit confirmation. It revalidates the
  complete plan before removing exact transaction-owned files; transaction backups are never
  silently pruned.
- Settings reports the total regular-file count and bytes in the backup tree. **Clear all backups**
  first builds and revalidates an exact plan containing only terminal transaction-owned directories.
  Local Windows locations can move that collection to the Recycle Bin; permanent deletion requires
  an explicit non-recoverable confirmation. Active, recovery-required, linked or reparse, and
  unknown directories are never included. Clearing completed backups removes their Undo availability
  but does not remove the Activity journal.
- Both 32-hex operation directories and transaction-referenced legacy 64-hex manifest directories
  are recognized; a directory shared by multiple terminal receipts is cleared once, and any
  conflicting recovery state protects the whole directory.
- After checking the files, cleanup checks the backup paths of unfinished Bulk Apply and Bulk Undo
  members again. If any of them needs a planned folder, the whole page stays. This includes a
  waiting batch marked as resolved because the person can undo that mark.
- Neither **Clear all backups** nor backup retention selects the `interrupted-stage` folder (see
  [Interrupted Applies](#interrupted-applies)).

> [!WARNING]
> Once a write's backup is released, Activity still records the change. For ordinary tag writes,
> the record alone cannot restore the file. Keep **Full file backup** for file Undo.

### Recovery capacity

Recovery capacity is a separate guard that keeps the recovery location from growing without bound.
It never deletes recovery evidence to make room.

| Setting | Default | Meaning |
|---|---|---|
| `recovery_limit_mode` | `both` | enforce the file-count limit, the disk-space limit, both, or neither (`disabled`) |
| `recovery_max_file_count` | 3,000 regular files | the file-count limit |
| `recovery_max_bytes` | 5 GiB | the disk-space limit |
| `recovery_min_free_percent` | 5% | projected free space below this produces a warning |
| `recovery_limit_sizing` | `manual` | `follow_proposal` enforces the proposal of each check's own measurement instead |
| `recovery_limit_proposal_share_percent` | 50% (1-90) | the share of the free space beyond the reserve a proposal may use |
| `recovery_usage_check` | `background_refresh` | how a write's capacity check measures the folder, for the desktop's writes and the automation service's (machine-local) |
| `recovery_usage_refresh_minutes` | 15 | the background walk's interval (machine-local) |
| `recovery_usage_headroom_percent` | 10% | the headroom below every limit that stale figures need (machine-local) |

- The desktop's writes (Review's Apply, the cover writes) measure the folder as the automation
  service's do, under `recovery_usage_check`: from the last walk plus every backup allowed since,
  refreshed by a background walk, with the folder walked first near a limit, without figures and
  before any refusal; `walk_every_check` keeps a walk per write (which can take minutes on a large
  network folder). The disk's free space and the folder's link checks are always read live.
- Preview measures the bounded tree without following links or reparse points and reports current
  and projected usage. Apply, artwork, Rename, managed-network duplicate recovery,
  auto-deduplication, API, CLI and MCP execution measure again immediately before changing a file,
  and alert or return an actionable error when the limit would be exceeded; the refusal says what
  was needed and what the volume could take. Disk-free percentage is reported separately.
- With background refresh, every allowed write still reserves its backup, a reservation is kept
  until a walk that began after it has finished, and a refusal is always decided by a fresh walk.
  Stale figures allow a write only with the headroom below every limit, and never past the hard
  maximum age.
- Since 0.9.7 the figures survive a restart: each count and each allowed write's backup room are
  stored in the database (`app_settings`, `recovery_usage:<digest>`), the room before the write
  starts.
  - Figures read after a start count as stale until the folder has been counted again (right
    after the start): they allow a write only with the headroom.
  - A write let through without its room stored marks the stored figures incomplete, before it
    starts. A restored or replaced database file, and a clock that went back, are never read.
  - Only the program that writes stores them, and it never takes writing to do so. A window
    that does not write keeps its figures in memory.
  - A server preview answers from the figures as the window's checks do. It lets nothing
    through: its write checks again.
- The recovery folder's measurement still refuses a link, a reparse point, a non-regular entry and
  its safety bound. It only skips entries another writer removes meanwhile, and its fallback to the
  last walk keeps every reservation made since (the figures only grow).
- A planned run's forecast is informational. A batch that is attempted after a capacity refusal
  still checks the folder itself, and a batch reported `capacity_not_attempted` wrote nothing. The
  duplicates batches' previews do not reserve capacity they never use.

### Raising a limit for one run

When a plan needs more than your saved limit, check the number of backups and their size.
Choosing **Raise limits for this run and apply** leaves your settings and older backups alone.
This applies to large Review selections, Write a cover, conversion, leveling, BPM and key,
Genres, batch tag edits, tag repairs, Repair files and whole-library Rename. The recovery
folder must still have enough free space. Review also offers a new check with database history.

### The proposed recovery limit

- The limit proposed from the recovery volume never permits growth into the low-disk reserve or into
  all of the free space: it is the folder's usage plus at most 90% (by default 50%) of the free
  space beyond the reserve, rounded down; without headroom it is the usage itself. A volume that
  cannot be measured gives no proposal; nothing is guessed.
- A limit above the proposal (even one the volume could never hold) is saved because you asked for
  it, with a warning (a confirmation in the desktop). No interface refuses it, and no interface
  raises a limit by itself.
- With `recovery_limit_sizing` = `follow_proposal` the enforced limit is the proposal of each
  check's own measurement, never more.

## Interrupted writes and startup recovery

### Classification and roll-forward

Startup recovery classifies incomplete intent, promotion and removal states and fails ambiguous
states to `RECOVERY_REQUIRED` without overwriting unrelated bytes.

- History reconciliation may later close that warning without a media write only when exact managed
  recovery evidence proves a retired duplicate source, or when every member of an interrupted batch
  is independently terminal or never started; the append-only resolution remains in History.
- Startup recovery and History reconciliation record an Apply as committed (roll forward) when its
  destination holds exactly the recorded after bytes and its backup exactly the before bytes, and
  the executor does the same right after an access failure that follows an in-place promotion; any
  other state stays `RECOVERY_REQUIRED`. The operation's hidden rollback copy is removed only while
  it holds exactly the backed-up original.
- If a companion Apply was interrupted at source removal and the source, destination and backups
  hold the recorded bytes, startup recovery can restore the original companion layout and retire
  the published audio. Windows verifies and removes the published copy by handle. On POSIX,
  recovery binds the file to an open descriptor and verifies its identity again after moving it to
  a private operation directory. A substituted destination is preserved and the operation stays in
  recovery attention.
- The same applies to a cover (artwork) Apply whose last checkpoint is its promotion, after a
  durable `RECOVERY_CLEANUP_INTENT` and a second reading of the evidence (migration
  `0057_artwork_recovery_roll_forward` allows that one transition). A rollback, a pre-promotion
  head, other bytes, or a missing or changed backup stay as they are.

<a id="interrupted-applies-0751"></a>

### Interrupted Applies

An Apply records `PREPARED` only after its staged copy is complete and verified, and
`PROMOTION_INTENT` before it renames anything, so an Apply whose journal stops at `INTENT_RECORDED`
never published a byte. Recovery closes such an Apply only from exact evidence:

- **Not promoted.** The source holds exactly the recorded bytes (size and SHA-256), a moved Apply's
  target does not exist, the backup holds exactly the source's bytes or does not exist, and a staged
  copy is absent or provably the operation's own incomplete copy: exactly the staging path its
  immutable manifest names (in the target's folder, `.<target stem>.<manifest id>.stage<suffix>`), a
  regular file that is no link or reparse point and none of the source, target or backup, and either
  not larger than the source or not a complete verified result (its audio payload is not the
  source's, or the managed values do not read back).
  - Such a copy is moved, not deleted: copied into
    `<recovery folder>/interrupted-stage/<operation id>/` (named without its leading dot), verified by
    size and SHA-256, described by a `receipt.json` naming the operation, the manifest and the
    source, and only then removed from the library folder through its opened handle after the
    handle's bytes are verified again.
  - When power fails during this move, a part of the copy or of the receipt is left there. The next
    recovery leaves the part and uses the next free name (`2-<name>`).
  - The journal records the move in the outcome's payload (`interrupted_stage`). A copy that cannot
    be moved this way stays, and so does the record.
- **Superseded.** A recovery-required Apply that never got past its intent and whose staged copy is
  gone is closed with the append-only `superseded` resolution only when a later committed, not
  undone metadata write of the same file (its intent recorded after this Apply's) started from this
  Apply's recorded bytes on its source path, or from bytes the journal reaches from them on that
  path through committed, not undone cover writes and truncated-frame repairs committed after this
  Apply's intent. The resolution names the later write and the writes between; the interrupted
  Apply's backup is left as it is.

The same rules, with the same evidence standard, cover:

- **Cover (artwork) Applies** interrupted at their intent: not promoted when the file holds exactly
  the recorded before bytes and the backup the same bytes, nothing or a strict prefix of them, with
  the operation's own staged copy (`.<name>.<operation>.stage`, not larger than the source) or
  partial backup moved into `interrupted-stage/<operation id>/` first; a larger staged copy stays
  for attention. Superseded when a later committed, not undone write started from exactly its before
  bytes on its path (a staged copy still left is moved first).
- **One file under two paths.** A file journaled under its mapped drive (`X:\Audio\...`, metadata
  writes) and under its UNC path (`\\nas\music\...`, cover writes) is recognized as one file, also
  in the file Apply rule.
- **An Undo** interrupted at its intent with a staged copy that matches the beginning or all of
  the Apply's verified backup, or a partial safety copy matching the start of the file it copies.
  Recovery checks the file identity and bytes again before removal. An Apply with a partial
  backup interrupted at its intent is likewise recorded as not promoted.
- **A cover Undo** interrupted at its intent: when the file holds exactly the Undo's before bytes,
  its staged copy is moved aside only when its safety copy is exact and the staged copy is a prefix
  of (or equal to) the Apply's retained backup, itself holding exactly the Apply's before bytes; a
  partial safety copy only when it is a strict prefix of the file and no staged copy exists.
  Anything else stays recovery-required.
- **An Apply interrupted while it copied its backup**: a backup that is a strict prefix of the
  source's bytes, with no staged copy, is moved aside (it would otherwise block every retry, whose
  manifest reuses the backup slot).

Each moved copy gets a `receipt.json` naming its kind (staged copy, partial backup, partial Undo
safety copy). Startup recovery and **Activity > All journal entries > Reconcile inventory** apply these
rules, reading the evidence again after the durable `RECOVERY_INTENT`; anything that changed in
between leaves the record recovery-required. No media file is written, and no backup is deleted.

At startup, BeatNeat also checks the hidden copy left by a stopped tag Undo, even if the song
is already back. It removes only the recorded temporary file while holding an identical song
or the verified original backup open. If the copy stays, Recovery names it for inspection.

### The recovery memo

The startup recovery memo only ever skips judging an entry whose rules, journal and journaled files
(by `lstat`: size, modification and creation/change time, file ID, device) are unchanged.

- It never resolves an entry, which stays recovery-required and listed in History.
- **Reconcile inventory** always judges again, and every entry is judged again at least every 7
  days.
- A tool write promotes a new file (another file ID), so a write of a remembered entry's file is
  seen.
- The memo file holds operation ids and digests only.

## The application database

### Backup and restore

Application-database backup does not copy music files. It uses SQLite's backup API to capture
committed database and WAL state, then verifies integrity, supported schema revision, byte count and
SHA-256 before promotion.

Restore is never performed while the database is open. A selected regular, non-link backup is copied
into an owned staging directory and described by a digest-bound plan. On the next launch the whole
plan is revalidated, current committed state is preserved in a rescue backup, old WAL sidecars are
moved aside, and the staged database is atomically promoted.

Any ambiguity retains the current database. A scheduled restore is postponed while another process
holds the writer lease.

> [!TIP]
> Back up the application database before you upgrade to a version that adds a migration. Several
> migrations refuse their downgrade while their journals hold entries (see [Append-only
> journals](#append-only-journals)).

<a id="bundled-sqlite-0795"></a>

### The bundled SQLite

BeatNeat keeps its SQLite library current: it monitors for SQLite updates and can update the
bundled library for you (`sqlite_library` = `bundled`, `sqlite_auto_update` = `automatic` by
default). Why it is safe:

- **One SQLite library per process.** `db/sqlite_library.py` chooses the library once, before the
  first connection (the setting saved in `sqlite-library.json` beside the database, or
  `BEATNEAT_SQLITE_LIBRARY`), and every connection of the process (SQLAlchemy, Alembic, the raw
  connections of backup, restore, retention, diagnostics, the writer lease and the playback server)
  goes through it. Two copies of SQLite in one process must never open the same database: on POSIX
  each copy keeps its own table of the process's file locks, so closing a file through one copy can
  drop the locks the other holds and corrupt the database. A change of `sqlite_library` is therefore
  saved for the next start, never applied to a running process.
- **The file format is the same.** SQLite's database and WAL formats have been stable since SQLite
  3.7.0. The bundled pysqlite3 0.6.2 (SQLite 3.54.1) and Python's own library (3.49.1 on Windows,
  3.37.2 on the Linux runners, the supported minimum) read each other's files. The tests prove it
  both ways with a WAL left un-checkpointed by a process that exits without closing
  (`tests/unit/db/test_v0795_sqlite_library.py`). No migration uses syntax newer than 3.37.2 (the
  static scan of `test_v0794_sqlite_portability.py` stays), so a fallback never meets a schema it
  cannot read.
- **A self-test before use, a safe fallback.** The chosen library must report SQLite 3.37.2 or newer
  and pass JSON1, a WAL database in a scratch folder, deterministic functions, the backup API and
  read-only URIs. A library that cannot be imported or fails falls back to Python's own, and
  `system.status` and the desktop say why. pysqlite3 is compiled with `SQLITE_TEMP_STORE=3`
  (temporary tables and sort spills always in memory) and STAT4; the application's temporary data is
  small, and `PRAGMA temp_store` is not relied upon.
- **Updates are staged, verified and reversible.** An automatic update (`sqlite_auto_update`
  `automatic`, a source or uv installation only) downloads the newer wheel only from PyPI's file
  host (`files.pythonhosted.org`), refuses a size or SHA-256 that differs from PyPI's index,
  extracts it beside the database (`sqlite-library/pysqlite3-<version>`; no absolute path, no `..`,
  no link, a bounded size), runs the self-test in a separate Python process and records it for the
  next start. Nothing is installed into the running environment (Windows locks a loaded `.pyd`, and
  `uv sync` would undo it). Staging waits while a write runs or the server drains. The next start
  activates it before any connection and records the attempt first; a start that fails the
  self-test, or a staged copy whose activation was never confirmed (a crash), is withdrawn and the
  previous library used, and that version is not offered again. An installer build only announces
  the update; the release process upgrades the package before a build
  (`scripts/check_sqlite_package.py`).
- **No data leaves the computer.** The checks read sqlite.org's download page and PyPI's JSON index
  anonymously over HTTPS with the update check's bounded client and pacing.

### Append-only journals

Every journal below is append-only (update and delete triggers refuse) with an insert guard that
enforces its transitions. Plex journals are written before the request to Plex.

<details>
<summary>The journals, their transitions and their migrations</summary>

| Table | Records | Transitions and guards | Migration |
|---|---|---|---|
| `lossless_conversion_events` | WAV/SHN to FLAC conversions | transition trigger | `0058_lossless_conversion_events` |
| `duplicate_recovery_events` | Library Delete, duplicate removals, folder-art quarantines (kind `library_delete`; `details.artifact = "folder_art"`) | refuses any event without a message or a source path; looked up by operation id or source path | `0059_duplicate_recovery_event_shape`, `0060_duplicate_recovery_lookup_indexes` |
| `plex_album_merge_events` | Plex album merges (duplicate albums, splits after a sync, Various Artists folders, partial consolidation) | `STARTED > MERGED > VERIFIED \| UNVERIFIED`, `STARTED > FAILED` | `0061_plex_album_merge_events`; the downgrade refuses while merges are recorded |
| `plex_playlist_carry_events` | playlist carries | `CAPTURED > RETARGETED* > CARRIED`, retryable `FAILED`, terminal `ABANDONED`; `CARRIED` refused without a successor | `0062_plex_playlist_carry_events`; the downgrade refuses while carries are recorded |
| `artist_name_events` (with `artist_name_authority`) | spelling overrides, unifications, `plex_artist_merge` operations | the transitions of each kind (`db/artist_name_repository.TRANSITIONS`) | `0063_artist_name_authority`; the downgrade refuses while decisions beyond the seed override or journal events exist |
| `plex_artist_repair_events` | Plex artist repairs and merges (`kind` `merge`) | transition trigger | `0065_plex_artist_repair_events` |
| `plex_various_artists_split_events` | the Various Artists split repair, per track | `STARTED > REPAIRED \| UNVERIFIED \| FAILED`, the run and path unchanged | `0074_plex_repair_journals`; the downgrade refuses while either journal holds a row |
| `plex_playlist_repair_events` | the past-removal playlist repair | `STARTED > EDITED \| FAILED`, `EDITED > UNDONE \| UNDO_FAILED`, `UNDO_FAILED > UNDONE \| UNDO_FAILED` | `0074_plex_repair_journals` |
| `review_decision_clears` | cleared fields beside their decision | insert only the sorted subsets of date, genre, track and disc | `0077_cleared_fields_regroup` (with a backfill of clips too short to fingerprint); the downgrade refuses while either new table holds a row |
| `plex_regroup_events` | Plex regrouping and track moves | `STARTED > MERGED \| UNVERIFIED \| FAILED`, then `UNDONE` or `UNDO_FAILED` | `0077_cleared_fields_regroup` |
| `mp2_container_events` | MPEG Layer II conversions | `STARTED`, `STAGED`, `ORIGINAL_RECOVERED`, `CONVERTED`, `FAILED` (`db/media_repair_journal.MP2_CONTAINER_SPEC`) | `0078_mp2_conversions_agent_matches`; the downgrade refuses a journal that holds entries |
| `plex_agent_match_events` | Plex agent-match changes | `db/plex_repair_journal.PLEX_AGENT_MATCH_SPEC` | `0078_mp2_conversions_agent_matches` |
| `duplicate_user_data_events` | user-data carries of removed duplicates | `STARTED`, then `CARRIED`, `PARTIAL` or `FAILED` (`db/plex_repair_journal.USER_DATA_CARRY_SPEC`) | `0079_duplicate_user_data_carries`; nothing backfilled; the downgrade refuses a journal that holds entries |
| `rename_user_data_events` | Plex user data of renamed files | `STARTED > MOVED \| ABANDONED`; `MOVED > CARRIED \| PARTIAL \| FAILED \| NOT_NEEDED` (`FAILED` retried); `CARRIED`/`PARTIAL > UNDONE \| UNDO_FAILED` (`db/plex_repair_journal.RENAME_USER_DATA_SPEC`) | `0088_rename_user_data_carries`; nothing backfilled; the downgrade refuses a journal that holds entries and drops an empty one |
| `plex_poster_repair_events` | Plex poster repairs | `STARTED > REPAIRED \| UNVERIFIED \| FAILED`, then `UNDONE` or `UNDO_FAILED` (`db/plex_repair_journal.PLEX_POSTER_REPAIR_SPEC`) | `0081_poster_riff_repairs`; the downgrade refuses to discard entries |
| `folder_rest_events` | the other files of an album that gets a new folder | `PLANNED > MOVING > PLAYLISTS* > MOVED`, `PLANNED > ABANDONED`, or `KEPT` alone; `MOVING` again after a stop; `MOVED > UNDO_PLANNED > UNDONE`, and `PLANNED` again when the songs' Undo failed | `0189_folder_rest_events`; the downgrade refuses a journal that holds entries |
| `riff_mp3_repair_events` | RIFF-wrapped MP3 remuxes | `STARTED > STAGED > ORIGINAL_RECOVERED > REPAIRED`, or `FAILED`; then `UNDONE` or `UNDO_FAILED` (`db/media_repair_journal.RIFF_MP3_REPAIR_SPEC`) | `0081_poster_riff_repairs` |
| `audio_repair_events` | duration header repairs, FLAC repairs, audio from backup copies, MP4 container repairs, trims of a song's start and end (the kind in the first event) | the RIFF repair's states (`db/media_repair_journal.AUDIO_REPAIR_SPEC`) | `0089_audio_repair_journal`; nothing backfilled; the downgrade refuses a journal that holds entries and drops an empty one |

Derived tables and indexes (no history):

| Table or index | What it holds | Migration |
|---|---|---|
| the decision-events index of the file-Apply trigger | derived data only; the trigger's rule is unchanged | `0064_file_apply_decision_index` |
| `audio_quality_profiles` | one measured profile per analysed file | `0073_audio_quality_profiles` |
| the batch refusal memory table | copied entry for entry from its earlier store (standing and cleared semantics unchanged) and written back on downgrade; the operation-run guard decides exactly as before | `0075_portable_guards_indexes` |
| `unsupported_media_files` | the audio files a scan saw but BeatNeat does not read; updated in place by scans; the downgrade drops it and the next scan rebuilds it | `0080_unsupported_media_files` |

</details>

## Providers, network and credentials

### Fingerprint and provider truthfulness

- The supported Windows setup uses official Chromaprint `fpcalc` 1.6.0 through Winget, and each
  persisted fingerprint records the detected tool and algorithm context. Machine-local installation
  evidence belongs in UAT records, not in this safety contract.
- If the configured executable is unavailable, the correct post-attempt state remains **Blocked —
  fpcalc is unavailable or unconfigured on this machine**.
- Live provider lookup still requires explicit enablement and an OS-keyring credential where the
  provider needs one. Missing credentials are blocked prerequisites, not no-match.
- Retryable and terminal failures are stored distinctly. A provider result must be persisted and
  sanitized before candidate evaluation. Unresolved is preferred over invented confidence.

### What is sent to providers

- A configured AcoustID lookup sends the Chromaprint fingerprint, duration and both authentication
  keys. The audio file stays on the computer.
- MusicBrainz receives recording identifiers or bounded title and artist cues for read-only metadata
  lookup.
- During explicit Deep Research, Wikidata and Apple's public track catalog receive the same bounded
  title and artist cue; only normalized structured song, performer, album and release-group
  identifiers are cached.
- These fingerprint and catalog requests send no audio or local paths. See [Privacy](privacy.md#network-behavior) for optional audio recognition and other services.
- MusicBrainz, Wikidata and Apple catalog read lookups need no account credentials. AcoustID
  requires the user API key and the application API key for a new lookup.

<a id="a-self-hosted-musicbrainz-mirror-0778"></a>

### A self-hosted MusicBrainz mirror

**Settings > Identification and research > MusicBrainz mirror** (`musicbrainz_mirror_url`, machine-local, empty by
default) sends every MusicBrainz request to a server you run yourself. Setting one up, securing it
and keeping it current are described in [Hosting MusicBrainz
locally](providers.md#musicbrainz-local-hosting). What stays guaranteed:

- **Only the configured origin is trusted.** Plain `http://` is accepted only for this computer
  (`localhost`, `127.0.0.1`, `::1`, and every address the name resolves to must be loopback); a
  mirror elsewhere needs `https://` with a certificate this computer trusts. Exactly that scheme,
  host and port may resolve to private addresses; every other destination keeps the HTTPS-only,
  public-address policy. Addresses are still pinned per request, redirects refused, responses
  bounded and proxies ignored, and musicbrainz.org is never accepted as a mirror.
- **A mirror that does not answer.** When the mirror does not answer (a transport failure, its
  shared cooldown, or HTTP 500/502/503/504), `musicbrainz_mirror_fallback` decides what a lookup
  does; a 404 or 400 is the mirror's answer and stands.
  - `public_rate_limited` (the default) sends the same request to musicbrainz.org with the project's
    User-Agent and no credential, through the public service's own shared limiter, breaker and
    coalescer; the mirror is asked again after its cooldown.
  - `wait` waits for the mirror's cooldown and asks it again, for at most
    `musicbrainz_mirror_wait_seconds` (300 by default) in all, then fails.
  - `fail` fails the lookup at once: the mirror's circuit breaker pauses its requests, and the
    tracks wait in the provider retry queue (Provider Retry Queued) until it answers or the setting
    is cleared, exactly as during a musicbrainz.org outage.
- **musicbrainz.org's own pace.** musicbrainz.org is never asked faster than one request per second,
  also when lookups fall back to it from the mirror. No request goes anywhere but the mirror and,
  under the fallback, musicbrainz.org.
- **The same gates.** A mirror's answers are MusicBrainz evidence like musicbrainz.org's: they pass
  the same validation, cache, Review and Full Auto gates. A mirror that is behind (replication, an
  old search index) yields older evidence, never a write outside those gates.
- **The server's own exposure is yours to close.** Publish its web port on loopback only
  (`MUSICBRAINZ_DOCKER_HOST_IPADDRCOL=127.0.0.1:` in musicbrainz-docker's `.env`) and never publish
  its search, database or Valkey ports: the search service runs Solr 7 in standalone mode, which is
  vulnerable to privilege escalation (CVE-2025-24814), and the database password is the repository's
  public default. Its MetaBrainz access token (`local/secrets/`) is a credential: never commit,
  share or print it.
- **Machine-local.** Settings profiles neither export nor import the mirror or its rate.

### Credentials

- **Automation API tokens.** The API server's bearer tokens (full access, and the playback-only
  token) are kept in Windows Credential Manager (or given by `--token` / `BEATNEAT_API_TOKEN`)
  and published only to files with a protected access list granting the signed-in user alone
  (verified after writing; nothing is written otherwise). They are never logged, printed or put in a
  URL; the connection file beside them holds no token.
- **The local `.env` file.** The local project `.env` is excluded by Git. A developer may keep raw
  usernames, passwords and keys in that local file, but it is still plaintext and must never be
  printed, attached to reports, committed, pushed, copied into tests or fixtures, or included in
  documentation or logs.
- **In memory and on disk.** Application secret fields use `SecretStr` to mask representations.
  Operational database settings use opaque credential references. Provider cache and normalized
  result validators reject credential-like keys recursively. Logging redacts nested secret, token,
  password and key fields.
- **Settings profiles.** Portable settings profiles contain only validated non-machine preferences.
  They exclude the credential references and values, the default library path, the `fpcalc`
  executable path, the backup path and the other machine-local settings. Import preserves those
  local values, rejects unknown or duplicate fields and indirect files, and requires a preview plus
  confirmation before persistence.

### Provider-cache retention

Provider-cache retention is separate from transaction-backup retention. Reducing provider-cache
retention may delete only normalized provider-cache rows and regular, non-symlink files inside the
versioned application cache directory. It reports counts and logical bytes after the operation and
has no path to media files, backups, journals, Review history, recovery state or Undo evidence.
Unlimited retention stores future normalized cache rows without an expiry timestamp.

### Update checks, crash evidence and SMB validation

- SQLite has a check of its own, which asks `pypi.org` and `sqlite.org`
  ([what is sent](privacy.md#update-checks)).
- The check for a new BeatNeat version sends only fixed GitHub API requests to `api.github.com` and
  includes no library, database or settings data. An optional GitHub token (`github_credential_ref`, kept in Windows
  Credential Manager) is sent with them, to `api.github.com` only and never on a redirect; no other
  credential is ever sent. GitHub answers anonymous checks for a public repository; a token is
  needed only when GitHub does not show the repository to an anonymous client.
- Crash evidence is local-only and never uploaded automatically. It excludes exception messages,
  locals, credentials and full paths.
- SMB validation is read-only and reports counts, latency and state rather than share paths.

## Failure and change handling

- Missing roots are marked unavailable. Corrupt or unreadable files are stored with errors and do
  not abort other files. Cancellation occurs at safe boundaries. Stale running jobs become
  interrupted after restart rather than being deleted or marked complete.
- When a source's size or mtime changes, its current fingerprint, provider, identification,
  confidence and Review state is invalidated. Historical normalized fingerprints, runs, provider
  results, candidates and evidence are retained for auditability and are no longer treated as
  current.
- Explicit Review decisions append detached snapshots in the same transaction as current-state
  changes. Database constraints and triggers reject malformed snapshots, direct updates and
  deletion. This audit history does not authorize tag writes, path changes, source removal or
  reversal of a decision.
- A storage outage never writes, fails or quarantines anything (see [Storage
  outages](data-safety/full-auto-batches-and-runs.md#storage-outages)).

### Library coverage and rescans

- `library.coverage.audit` only lists folders and reads the database: it opens no audio file,
  follows no link, changes nothing, and is bounded (2,000,000 listed entries) and cancellable. A row
  is reported gone only when its folder's listing proves the file absent after a complete walk,
  never under an offline root or a folder that could not be listed.
- The rescan state is one database document (`app_settings`), written only when a scan completes. An
  automatic rescan (`library_rescan_after_rule_change` = `automatic`; the default, `propose`, only
  proposes it) is an ordinary read-only `library.scan`: it inventories files and never changes,
  moves or deletes one, and starts only when the process may write and nothing else runs.

## Testing and production safety

- Development and UAT never write to a production library or a normal application database; they use
  synthetic or sandbox media (see [The synthetic UAT sandbox](#the-synthetic-uat-sandbox)).
- A bounded recovery incident on a production library may be explicitly authorized by its user. That
  exception requires a database snapshot, exact transaction or source evidence, preservation of
  displaced bytes, staged promotion, full decoder verification and a private recovery report. It
  expires when that incident completes and does not authorize unrelated production writes.
- Writable release qualification should use synthetic or sandbox media. Any live-library Recycle Bin
  check must use an intentionally disposable copy and verify restore behavior for that exact
  filesystem.

## Related documentation

- [Documentation index](README.md)
- [User guide](user-guide.md): the workflows that lead to each write
- [How BeatNeat works](business-logic.md): the decision rules and the setting behind each one
- [Privacy](privacy.md): what leaves your computer
- [Providers](providers.md): every external service and its limits
- [Automation](automation.md): the operations named on this page
- [Architecture](architecture.md) and the [developer guide](developer-guide.md): where the write
  paths live in the code
