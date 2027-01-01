# Plex

**[Data safety](../data-safety.md)** · Previous: [Duplicates](duplicates.md) · Next: [Research and curation rules](research-and-curation-rules.md)

Plex operations are independent from file transactions. Each one previews, binds its plan into a
confirmation, journals before it asks Plex, verifies by reading Plex again, and never edits a media
file, the inventory or a library-wide Plex preference. A Plex failure never touches a media file.

## Synchronization

- Preview binds the exact selected inventory paths, current size and nanosecond mtime, library key,
  path mapping, comparison results, targeted directories, direct field changes and refresh policy.
  Execute rebuilds that preview and accepts only the matching digest.
- Plex locks changed Title, track Artist and Date fields. Album moves use paired album and
  artist names without nested locks. The field journal saves the server and library, item
  identity, exact values, locks and confirmed edit before the request. A fresh read records
  what Plex kept. Undo requires that same state and no later request. A failed or interrupted
  read leaves the change unverified. A missing copy gives no permission to change Plex.
- Blank media values preserve Plex by default. The opt-in clear policy is
  restricted to Album and Date, while empty Title/Artist and artwork deletion cannot be automated.
- Artwork content is compared through bounded perceptual hashes, and a changed embedded cover is
  uploaded only after the payload is verified or reduced below Plex's 10 MB limit.
- When Artist/Album changes re-parent a track, synchronization waits for bounded metadata
  convergence and reloads the new album parent before starting the separate parallel cover-upload
  phase. Direct updates therefore do not depend on **Prefer local metadata**.
- Required path discovery scans each shallow affected directory at most once, monitors the
  asynchronous `refreshing` state with a bounded timeout, then polls accepted path and field changes
  to convergence. Path identity includes all returned media parts, canonical case and Unicode
  matching, and only an unambiguous relative-path alias; ambiguous aliases fail closed. One
  confirmed full-section refresh is permitted when a targeted refresh is rejected or remains
  unresolved after bounded retries.
- Physical path discovery may reuse a bounded 30-day persisted path/rating-key identity. The entry
  is configuration-digest-bound, contains no credentials or metadata, and is accepted only after a
  fresh live rating-key response still lists the exact mapped physical path. Expired or mismatched
  entries are deleted and normal indexed path discovery runs instead. The path-identity cache file
  is a cache: a lost refresh only costs a lookup.
- Residual title, artist, album and date differences are retried once, serially, after Plex's
  parallel update lane settles and before any album-parent artwork upload. This bounded retry
  prevents shared generic parents from producing a last-writer race without turning synchronization
  into an unbounded loop.
- Plex artwork uploads are deduplicated by the current verified album-parent rating key: one
  highest-resolution readable local cover is sent per parent, and every selected track is verified
  after. Post-upload verification evicts only affected remote perceptual fingerprints, retries one
  exact album-parent upload, and records a remaining valid alternate rendition without claiming byte
  or visual equality.
- The complete selection is verified before the operation reports success. A Plex failure is
  recorded as a terminal workflow event and never rolls back an already committed file Apply.
- Automatic mode (`plex_sync_mode` = `automatic`) is an explicit saved opt-in; manual mode is the
  default.
- A credited name is never resynced: `plex.check` leaves `credited_name` files out of
  `resync_paths`, and `plex.check.resync.preview` leaves them (and `id_names_one_member` files) out
  too (`left_out`), because a resync would re-parent the album under the credited name.
- Unfetchable posters and the joint-credit rules only change verdicts: they decide what `plex.check`
  reports and what a confirmed resync uploads; nothing is written without the existing previews and
  confirmations.

## When Plex is busy

A busy Plex never changes what is written.

- Only Plex reads are retried when Plex did not answer (a timeout, a refused or reset connection,
  HTTP 429/502/503/504), with bounded backoff and one retry window per operation. A refused request
  is not resent, and nothing that changes Plex (an edit, an upload, a merge, a scan request) is ever
  sent twice.
- A batch writer's post-write Plex step that still fails leaves the committed files as they are and
  names them, with the operation that covers them (`plex.album_duplicates.audit`, or `plex.sync`
  with exactly the batch's arguments).
- The consolidation preview and its verification see every album container the audit grouped,
  compilations and live albums included, and a listing Plex did not filter by artist fails closed.

## Lookups and waits in a batch

A batch's Plex lookups and waits never change what is written or when a batch commits.

- The artist-name unification reads Plex's highest track rating key before it writes, and then binds
  a file to a Plex item created since only when exactly one such item holds exactly the file's path
  (no case, punctuation or alias folding): the same evidence a cached path identity carries, re-read
  from Plex. Every other file keeps the exact-path lookups, and a listing that fails or is out of
  order is ignored.
- A renamed file is not looked up before its folder's scan; after it, it is verified like every
  file.
- A scan wait goes on past its bound only while Plex is indexing the batch's files, and never past
  `plex_scan_wait_max_seconds`.
- The unification's sync also writes the files' own title, date and artwork to Plex
  (`artist_unify_plex_sync_all_fields`, on by default), the values the full `plex.sync` writes, and
  its verification covers those fields.

## Playlist carry

Capturing a moving file's playlist entries only reads Plex (`GET /playlists`, playlist items) and
writes the append-only journal `plex_playlist_carry_events`.

- Capture never blocks or changes the confirmed file operation: a refused read is reported
  (`capture_failed`), and the operation's own safety checks, receipts and Undo are unchanged.
- A carry changes only Plex playlist entries (add, move, remove one stale entry of the moved file)
  and never media, the inventory, smart playlists or another playlist.
- If Plex answers HTTP 404 when BeatNeat reads the playlist, BeatNeat stops trying to restore
  that entry. Other read failures leave it available to retry.
- It never runs while the moved file is still at its old path, never treats the moved file's own old
  Plex item as its successor, never adds an item a playlist already holds, runs one at a time per
  process, and re-reads every playlist it changed to verify the result.
- `library.delete.execute`'s `successor_paths` and `duplicates.recycle.execute`'s
  `playlist_successor` must name existing files that are not being removed; they never change which
  files are removed.

## Ratings and plays of renamed files

The same scope records each renamed file's Plex user data (`plex_rename_user_data_carry`): it
reads Plex (`file=` lookups, `GET /library/metadata/{keys}`) and writes the append-only journal
`rename_user_data_events` before the file moves.

- A refused read never blocks or changes the confirmed rename (`user_data.status`
  `capture_failed`); removals record nothing.
- The carry writes only the new item's listener data in Plex (`/:/rate`, `/:/scrobble`, the
  section edit adding tags), never media, the inventory or another item. It runs once Plex has
  indexed the new path, one carry at a time per process, never lowers or replaces a rating the new
  item has, adds no plays Plex already shares by guid (at most 1,000 scrobbles per file), reads
  every change back, and journals `CARRIED`, `PARTIAL`, `FAILED` or `NOT_NEEDED`.
- `plex.renames.user_data.undo` takes a carry back by the duplicates' rules (the rating only while
  the item still has the carried one; plays by `/:/unscrobble` and a scrobble per own play; added
  tags removed with the field's lock as it was) and journals `UNDONE` or `UNDO_FAILED`.

## Album merges and splits

`plex.album_duplicates.audit` and `.consolidate.preview` only read: Plex `GET` requests (album
pages, artist albums, album tracks, album items), inventory rows and, bounded by `max_tag_reads`,
the tags of files without a current inventory row and the MusicBrainz ids of three files per
container. A report is a new file under `<data>/reports/`.

- Execution changes only Plex's album hierarchy, through Plex's merge command. It binds the exact
  containers, their track rating keys and the primary in the preview's confirmation id and
  recomputes all of it before any request; a difference refuses the whole batch.
- Groups with a keep-separate reason (different agent releases, album artists that are not aliases,
  conflicting editions or release groups, unproven years or Various Artists titles, placeholders,
  unreadable containers) are never included.
- Each group is one append-only operation in `plex_album_merge_events`; `STARTED` is written before
  the Plex request and carries every original container and track.
- A merge cannot be undone by the tool: the journal is the record a manual split or repair would
  follow.

A Plex sync (and the artist-name unification after its sync) merges album containers only when it
can prove they are its own (`merge_album_splits`):

- not an online agent match, holding only tracks the operation itself reparented (the unification:
  only its written files), not the album of any of its tracks before its edits, and created after
  the operation started (a rating key above the library's highest album key, read with one `GET`
  before the first edit or write; without that read the unification merges nothing);
- a container that is not proven its own is never merged, only reported;
- the keep-separate rules above decide every group first, and every merge uses the same append-only
  `plex_album_merge_events` operation (`STARTED` with every container and track before the request,
  then `MERGED`/`FAILED`, `VERIFIED`/`UNVERIFIED`), with `origin` and `cause` in its details;
- there is no automatic Undo; `merge_album_splits=false` makes the unification's own check report
  only.

Every album merge the sync makes for a Various Artists folder (its containers, proven one album only
by one folder's Various Artists tags, and an emptied container the tracks left) is journaled in
`plex_album_merge_events` before Plex's request and verified. A container that still holds a track,
carries an agent match or has another title is never merged. A partial consolidation journals a
mixed group's same-folder parts like every album merge (with their folder) and verifies them with
the other folders' containers left in place.

## Regrouping and the post-scan sweep

- `plex.regroup.execute` journals before Plex is asked: it writes `STARTED` (every container's
  rating key, title, artist, year, guid and tracks) to `plex_regroup_events` before the merge,
  verifies with `plex.check`, and `plex.regroup.undo` reparents the merged tracks to the album title
  and artist their containers had.
- It never merges a container that also holds another album's tracks, stays within one folder by
  default, and never renames or moves a file or folder (a folder round trip is advice only). Plex is
  changed only through its own API; the media files are not touched.
- A track whose tags Plex did not take is moved on its own by a reparenting edit (the album, album
  artist, date and a differing track artist from its tags; `plex_regroup_ignored_tags` =
  `move_tracks`). The container it leaves is never renamed or merged, so a container holding two
  albums' tracks is split track by track. The move is journaled with the container and the Plex
  fields the track had, and the undo puts the album, album artist and date back (a track artist the
  move set stays). The regroup's shared-container moves are these same reparenting edits, bound into
  the confirmation, journaled with the container each track left and undone by `plex.regroup.undo`.
- The post-scan sweep (`plex_post_scan_sweep`) changes Plex only through the journaled re-sync and
  regroup. It reads the tracks Plex created since its watermark and checks them; it repairs only
  while `plex_post_scan_sweep` is `automatic` and `plex_sync_mode` is `automatic`, runs in the API
  server only while it holds the writer lease, accepts writes and runs nothing else (never while it
  drains), and touches no media file. Its state is one `app_settings` document.

<a id="artist-items-in-plex"></a>

## Artist items in Plex

`plex.artists.audit` only reads: Plex (GET: the artist catalog, the track catalog with only rating
keys and file paths, one page at a time; for a name or a few items only their tracks and folders, at
most eight requests at a time), inventory, identification-candidate and artist-name
authority rows and the local alias graph. No media file is read or written by any `plex.artists`
operation; a report is a new file under `<data>/reports/`.

**Repair.** `plex.artists.repair.execute` changes Plex only, and only what its confirmation names.
It re-plans the items and refuses unless the confirmation matches exactly (each item's rating key,
title, sort title, guid, field locks and exact track rating keys, the steps, the re-file targets and
the settings), then per item:

1. journals `STARTED` (the before-state and the plan) in `plex_artist_repair_events`; an item that
   cannot be journaled is not changed;
2. sends its steps in order through the service's Plex mutation coordinator: remove a contradicting
   agent match (re-read until Plex shows a local guid; otherwise the item stops before its title
   changes), set the title (and a changed sort title) with their locks, and re-file tracks by their
   tags (album artist and album only); each step is journaled with what Plex showed before and
   after;
3. verifies by reading the item, its tracks and every re-filed track again (`VERIFIED` /
   `UNVERIFIED`), or journals `FAILED` with the steps done.

A retitle also sends the sort title when Plex showed none (an absent sort title is the current
title), so the previous title does not stay the sort title. The verification accepts an absent sort
title only when the sort title sent is the title Plex shows and its lock is as sent, every other
check unchanged.

Never changed by a repair: the Various Artists container (an item with a Various Artists track), a
title lock this tool did not set, the title or match of an item holding tracks that are not
inventory files, duplicate items (no merge), and library-wide Plex preferences.
`plex.artists.repair.undo` refuses an item whose title changed since the repair; it restores the
previous title, sort title and locks (the previous title as the sort title it was) and matches a
removed agent match to the guid Plex reported before (`UNDO_STARTED`, `UNDONE` or `UNDO_FAILED`,
retryable). Re-filed tracks are not moved back; the journal keeps each one's previous album and
artist rating keys.

**Merge.** `plex.artists.merge.preview` only reads (the item details, each item's complete track
membership, the inventory rows of its files). `plex.artists.merge.execute` changes Plex only, and
only what its confirmation names: it re-plans and refuses unless every item of each artist (rating
key, title, sort title, guid, locks, exact track rating keys), the primary, the duplicates, the
retitle and the settings are unchanged. Per artist it:

1. journals `STARTED` in `plex_artist_repair_events` (`kind` `merge`; the primary's and every
   duplicate's state, track rating keys and album rating keys, the expected tracks) before the Plex
   request; an artist that cannot be journaled is not merged;
2. sends Plex's merge (`PUT /library/metadata/{primary}/merge?ids=`) through the service's Plex
   mutation coordinator and journals the step;
3. verifies by reading Plex again: the duplicates are gone, and the primary keeps its guid and holds
   every expected track with its rating key (play counts, ratings and playlist entries live on the
   tracks). Only then, when the primary holds another spelling, it sets the canonical title with the
   repair's retitle and verifies it; otherwise `UNVERIFIED`, and the title is left.

Never merged: an artist without a canonical spelling, Various Artists, items whose titles resolve to
different identities, a duplicate matched to another online artist, holding other artists' tracks or
tracks that are not inventory files, or (by default) tracks tagged with another spelling. When two
or more items are agent-matched under different spellings, the multi-match spelling rule
(`plex_artist_merge_multi_match_spelling`) may give the artist a spelling (the stored MusicBrainz
name, by default) and then merges those agent matches into the chosen item. The setting is bound
into the confirmation and journaled, the preview names the spelling's source, and tracks of several
MusicBrainz artists, no agreeing title or a tie leave the artist unmerged. The MusicBrainz name is
read from stored research only; no live MusicBrainz request is made.

A merge is not undone by the tool (Plex restores no merged item; Split Apart in Plex Web creates new
items): `plex.artists.repair.undo` returns `not_undoable` and changes nothing, and the journal keeps
every merged item's rating key, title, sort title, guid, locks and track rating keys for a manual
reversal. Merges are another `kind` in the details of the same journal.

**After an artist-name unification.** The Plex steps follow the committed writes and never change
media: the existing `plex.sync` path for the written files (artist, album artist and album), an
exact rewrite of the track credit (`originalTitle`, locked, no reparenting) where Plex holds another
spelling of the same identity for a written file, then artist merges through Plex's merge command. A
duplicate artist item is merged only when it is a local item of the identity (or one with the
canonical item's guid) and every one of its tracks is a file whose album artist is now the canonical
spelling; distinct agent matches are never merged. Each merge is an append-only `plex_artist_merge`
operation in `artist_name_events` (`STARTED` with the canonical item and every duplicate's albums
and track rating keys before the request, then `MERGED` and `VERIFIED` / `UNVERIFIED`, or `FAILED`);
verification requires the duplicates gone and every track under the canonical item with its rating
key. A Plex artist merge has no automatic Undo; the journal is the record a manual Split Apart
follows.

**Agent matches.** `plex.artists.agent_mismatch.execute` changes only the artist's Plex match, after
the preview's confirmation (an override is bound into it). It is journaled before the request with
the guid, title and MusicBrainz ids it had, read back, and undone by matching that exact guid again.
Media files are never touched; the files' own ids change only through the [agent-match file-id
rewrite](repairs-of-earlier-writes.md#joint-credits-and-acts-that-share-a-name).

## Various Artists

- `plex_various_artists_tag_authority` (default `enforce`) changes only the album artist `plex.sync`
  expects and sets in Plex (Various Artists for a file tagged as a Various Artists album's track);
  media files, the inventory and the tags are never written. The compilation flag is read,
  read-only, only for files without an album-artist tag, at most 5,000 per comparison.
- `plex_various_artists_split_repair_scope` = `decided_only` (the default) narrows what Plex work
  may change: a track whose Various Artists album artist nobody decided is never moved by the split
  repair, a re-sync or a post-write sync (each expects the album artist Plex shows); it is only
  reported (`needs_research`, `va_needs_research`). Deciding reads the database only (applied
  proposals, Review decisions) and the convention albums' titles; no file is read or written. The
  scope and the convention albums are bound into the repair's confirmation, so a changed setting
  refuses an old preview.
- `plex.various_artists_splits.audit` only reads Plex and the database. The repair is
  confirmation-gated (the paths and the re-sync settings are bound), refused under
  `allow_track_artist`, journaled per track in the append-only `plex_various_artists_split_events`,
  paced and stoppable between batches, and idempotent: a track no longer split is skipped.

## Re-checks after a batch

- Delayed Plex re-checks happen in the plex step (`tranche_plex_rechecks`, default `plex_step`).
  Nothing is skipped: every file a tranche wrote is compared in Plex (posters included when
  `plex_check_artwork` is on) at least one settle delay after its batch's Plex verdict; with
  `plex_check_artwork` off, and for a pilot a reviewer looks at before the rest, the re-checks stay
  with the writes. Renamed files are resolved by their path, and what differs is re-synchronized
  within each row's field scope (a preserved release, a held row's cover). A job paused before its
  plex step re-checks on resume.
- The tranche's Plex re-sync publishes only the fields each row's write may (never a preserved
  release's kept album or cover).
- Kept differences (`plex_retry_kept_differences`): only a difference with the same file and Plex
  values a sync of the same batch already sent is left unsent; it stays reported and the plex step
  re-syncs it. A changed difference is repaired.
- One poster per album (`plex_poster_upload`, default `once_per_album`): the album's canonical cover
  is uploaded, and every poster is still verified.
- The overlapped Plex tail (`full_auto_plex_tail`, default `overlap_next_batch`): the next batch
  writes only files whose folders are not under the earlier batch's scan roots (nor hold them); one
  tail runs at a time; the run returns, and a drain completes, only once every tail has finished.

## Posters

The poster repair (`plex.posters.repair.execute`) changes only Plex. It uploads a copy of a cover
the album's own files embed (never a provider image; listed in the preview for a reviewer, bound by
SHA-256 and the tracks' identities), journals the poster Plex had selected in
`plex_poster_repair_events`, and never writes a media file. Its undo selects the former poster again
only where Plex still lists it.

## Plex database backups, logs and health

- Plex's database folder (`plex_database_folder`, machine-local) and Plex database backups are only
  read. `library.duplicates.user_data.audit` opens the named file with an immutable, read-only
  `file:` URI on the application's SQLite library (`db/sqlite_library.connect`): no lock, journal or
  WAL file is created and nothing is written. It reads plain tables only (Plex's full-text tables
  use a tokenizer no other SQLite has and are never queried) and refuses a file with a non-empty
  `-wal` beside it (a live database). Copy the backup first; the live Plex database and the Plex
  server's files are never opened.
- A bare backup file name given to `library.duplicates.user_data.*` is read from that folder with
  the same immutable read-only URI, and the live database's own names are refused there.
- Plex's log download is read-only and redacted: the backup check reads `GET /diagnostics/logs` and
  `GET /butler` only, keeps no log file, bounds the zip (entries, declared sizes, line lengths) and
  redacts every token-like value before a line is returned or cached.
- The Plex health tracker keeps a small state file in the data folder; the backup check lists Plex's
  database folder and never opens or writes a file there.

**[Data safety](../data-safety.md)** · Previous: [Duplicates](duplicates.md) · Next: [Research and curation rules](research-and-curation-rules.md)
