# The write path

**[Developer reference](../developer-reference.md)** · Previous: [Full Auto, tranches, batches and operation runs](full-auto-and-runs.md) · Next: [Artwork](artwork.md)

`application/metadata_mutation.py`, `bulk_metadata_mutation.py`, `artwork_mutation.py` and
`filename_rename.py` execute exact manifests: intent, verified backup and staging, no-replacement
promotion, projection, recovery and Undo. The user-level contract is in
[`data-safety.md`](../data-safety.md).

**The final file check.** Use `application/exact_files.py` after the transaction has recorded
the required intent. Keep the approved size and SHA-256 with the call. A later size and timestamp
alone cannot identify the file. `hold` reads through an open handle. Pass the surviving handle
to `retire`, or use `retire_after_restore` for a pair of copies. `move` requires a free name.
On Windows it renames the open file with replacement disabled. `publish_link` holds a prepared
song through creation of the new link. A changed destination blocks source removal.

For in-place writes, `replace` checks both files through open handles, then checks each
name and performs one atomic `os.replace`. There is no intermediate name to recover on
restart. Windows blocks writers and closes the handles immediately before replacement.
No permission change or extra stream copy is required. POSIX keeps the handles open.

`finish_file` gives the song its creation date and its Hidden and System marks. It does so at the
final name, never on the stage: a Samba share stores Hidden while a name has a leading dot.

The last look at a name comes after the last long read. `remove_verified_file_by_handle` asks
again after its verifier, before it takes off a read-only mark and before it deletes. On a WSL
drive a deletion by handle removes whatever file has the name by then.

Compare a name only with the file ID from the open: `exact_files.Opened` keeps it, and `Held.info`
is the same. Never ask an open file for its ID again. Once anybody looks at the name, a WSL drive
reports the ID of the new file there, while the open file still reads the old bytes.
`test_exact_files_ledger.py` refuses such a comparison in the write families.

A matching device and nonzero file ID bind a name to an open file. A different or missing
ID proves nothing. Then the size and SHA-256 of the file at the name decide. Reads of a long
recording over a network are slow, so `exact_files` asks for them only where they count:

| Question | Without a lasting ID |
|---|---|
| Does this name lead to the file that is open here? (`still_named`, `bound`, `Held.reaches`) | No read. Size and times agree at the name and in the open file, and the system knows the open file by this name (Windows, Linux). This is only an early answer. Otherwise the bytes are compared. |
| May a step now replace this file or remove the other copy? (`Held.check`, `release_for_replace`) | One read by name. An open handle proves nothing, also on Windows: a program on the server or in Linux behind a WSL drive is never asked. |
| May the last other copy of an original go? (`Held.provable`, `retire` with `last_original`, `restored_file.release_recovery_copy`) | No. It stays, and the notice names it. Equal bytes don't count either: another save can arrive while they are read. |
| Did the replacement arrive? | One read by name. |
| May this file be retired? (`recovery_retirement`) | Linux and macOS read the file that was moved into the private folder, not the handle opened before. |
| Is this copy complete? | The bytes are hashed while they are written. A tag change proves its copy through the move that names it. A cover change reads its copy back once. |

macOS has no name for an open file that BeatNeat relies on, so it compares the bytes more often.
`tests/unit/application/test_v092_share_reads.py` counts whole reads for ten changes on four
kinds of drives and allows at most half as many again as 0.9.1 needed.

**Releasing a backup.** `backup_policy.release_committed_backup` needs an answer to one question:
is the file there that makes this backup an extra copy? `still` has no default. Tag and cover
writes use `release_after_write(receipt, root)`. It looks once at the name, right before the
removal, and reads nothing. `receipt.written` is what the drive showed at the name right before
the last check of the written bytes. If the song has changed or moved since, the backup stays.
The result lists the texts in `backup_notices`, and the window shows them.

**Interrupted restores.** `interrupted_restores.recover_interrupted_restores` runs at the start and
lets the files decide. A file that can't be read, or whose folder or drive is away, can't decide
yet. Then an app setting `interrupted_restore:<operation ID>` keeps the reason, and
`waiting_restores` shows the restore on Home. A restore that runs now never has this mark. Try
again now and a second restore of the same removal settle it (`asked`). They also close a restore
whose folder is gone for good.

`restored_file.shown_notices` cuts a long list of kept copies for a window or a journal entry. It
names the folder that has them all. The results of an operation keep the full list.

A move never takes back what it finds at the new name. Another program may have saved there
just after the move. Its file stays visible, also when the change fails.
A hard link fallback must pass the same checks before retiring the old name.
Directory handles for private retirement folders still need a reliable identity.
For rollback of a new shared album copy, also compare the modification time and Windows
creation time by name with those observed after publication, allowing for drive rounding.

A save between the last check and replacement can still be overwritten without detection. The shell
also takes names for Recycle Bin moves. See the [user guidance](../data-safety.md#when-another-program-saves-the-file)
and the reviewed exceptions in `tests/unit/application/test_exact_files_ledger.py`.

A reader of a staged move may deny delete access briefly. Apply and Undo wait for it
and recheck the stage's identity and contents before publishing. A locked folder picture
fails the initial access check before a managed recovery folder is created.

After the server can answer requests and the writer accepts work,
`automation/earlier_failure_count.py` counts candidates once from the journal alone.
`system.activity` exposes this count by kind and time under `earlier_failures`, without
file names. There is no drive probe, file read or operation run for this count. The
[Activity check](../user-guide/activity-undo-and-recovery.md#check-earlier-failures)
and `history.recovery_attention` with `earlier_failures` set to true read the files afresh.
The ordinary recovery report and its totals stay separate. Each direct call checks
at most `limit` earlier failures from `offset` and returns `next_offset` if more remain.

For a longer check, submit the same request with `operations.runs.submit`. The run
reports progress, supports Pause, Continue and Cancel and records only counts and
position. It accepts no paths. Continue uses the original page. If a server drain
paused the check, it waits for an explicit Continue after restart. The direct call
supplies individual observations.
The caller reads each page of journal evidence in order, releases its connections
and sends small batches of file checks to `parallel_work.ordered_map` in the shared
pool. The worker count respects both the process and network drive read limits.
Activity adds completed rows in order. Cancel keeps the findings already shown.
Each row includes the intended change, original event time, recorded outcome
and file path separately from the current observation. The dialog shows local time.
One background lookup per page uses Activity's existing focus traversal to find
operation IDs in grouped rows. Only those rows offer **Open in Activity**.
The original details remain available even if the Activity lookup fails.

`db/earlier_failures.py` selects failed conversion, companion creation and removal
operations by event type and excludes later outcomes before file reads.
`application/earlier_failures.py` checks the stored plan against the current files,
using the original operation's evidence, including its backup where required.
It distinguishes an unavailable drive from missing or contradictory evidence.
Results describe the files at the time of the read. They cannot finish a transaction,
supply a confirmation or clear a recovery hold.

Filename Rename journals the exact identities of its companion files in the existing plan
document. The transaction creates all verified backups before the first move. It publishes
each destination without replacement, verifies the target, and then removes the original.
Windows removes the verified file object by handle. Other platforms verify the moved inode
in an exclusive operation directory before removing it. Shared folder images move after
the audio files leave. Undo revalidates the persisted plan, the current targets, the original
paths and every backup.

`application/album_handover.py` checks the proposed arrivals before Rename or Bulk Apply
binds playlists. A folder's songs alone cannot prove who owns a cover. A collision that
stops the plan from moving the album's cover can keep an incoming album out. The
original row keeps its refusal. Each album that waits names its immediate neighbour.
The comparison uses the album artist, falling back to the track artist. A pattern that
deliberately puts several albums together allows them to share a folder.

Bulk Apply compares the approved tags and rebuilds a held member's manifest at its
current path. When a shared image moves with the last song, the old folder must
empty before new songs arrive. Songs leaving the destination must also go before
the image arrives. A swap with even one moving image therefore keeps both paths
unchanged and directs the user to Rename.
Review shows the current and proposed values in the resulting order. An actual shared
image copy still requires one album at both ends (`application/folder_image_owners.py`).

Rename and Review Apply can warn about a cover beside songs of another album. A cover
above disc folders can prompt a warning without moving. When the last album in a
folder may take a cover, `InventoryRepository.rename_destination_with_previous_albums`
checks earlier neighbours in one existing destination lookup. If the destination
already has an image with that role, Rename skips the history lookup and the normal
companion check explains the refusal. The history query uses the range index on
`inventory_path_history.normalized_path` and excludes subfolders and songs still there.
The history records paths. An album's current tags may have changed since then. Neither
proves who owns a cover. These hints appear in `folder_image_notes` only when relevant.
Undo warns about late songs and names both covers if the same role now has another
format. An occupied original name still blocks the return. The warning excludes
files this Undo itself takes out. A later Rename names both pictures when the
same role occurs twice in the source folder. A real destination conflict keeps
its separate reason for the handover checks. A second clash over a file name
cannot replace the first reason in the album summary.

When Rename copied a front cover, Undo sends that copy to recovery. When Rename
moved the cover with the last songs of a folder, Undo moves it back. In both
cases, if no other front cover stays, `recovered_cover_notes` checks the songs
still there against the departing album on disk, including unscanned songs. The
preview and result name up to three matches. For a copy they name the original
folder only after a fresh size and SHA-256 match. For a moved cover they name
the folder it goes back to. The album moves of a whole-library Rename give the
same notes. These notes have no say in the Undo checks.
If the last songs followed the copy in a later Rename, Full Auto Undo can refuse
to restore a song beside a shared image until that Rename is undone.

For a server Undo, the desktop checks the returned Undo ID against the committed
journal and checks that its parent is the requested Rename. The backup paths
belong to that original Rename. The completion notice uses the Undo ID.

Metadata Apply detects companions during shared manifest planning and retains the source path
for tag writes. The executor rechecks any path change before intent, before promotion, and before
source removal. A new companion discovered at execution stops the proposed path change and the
transaction preserves the original audio.

What else is in an album's folder follows its songs in a step of its own, so one scan that a program
holds open never puts a whole album back. `application/folder_rest_plan.py` lists the files.
`domain/album_extras.py` holds the rules and the word lists: which folder is an album's own, and which
files come with an album. Every doubt leaves the files where they are, and only the confirmation of a
Rename can decide otherwise, for a folder it names. The confirmation binds that list as `folder_rest`: in the Rename plan, or
in the manifest of the album's last song. `application/folder_rest.py` runs inside the executors. It
records the list in `folder_rest_events` before the songs move, lists the folder again right before the
write, and moves nothing but reviewed files. No file moves before the journal has taken the step
`MOVING`, and a running write's list is never settled by another one.

`exact_files.move_by_number` renames the files on their drive. It neither reads nor copies them: the
file's lasting number proves the move. On a drive without such numbers `exact_files.move` reads each one
once, up to 500 MB in one write. Then the empty folders go. Undo makes them again and brings the files
back before the songs. A start settles an open step by looking where the songs are.

`application/playlist_file_updates.py` locates matching local playlists in available saved roots.
Each process keeps a bounded cache of directory listings. Plans check directory identity and times
again and relist changed directories. Playlist contents are read and verified on every plan.
Windows checks the native directory change time alongside the file ID and modification time.
Recently changed folders are listed again until distinct timestamp values can be relied on.
Folders without a usable file ID or change time are listed again on each plan.

Preview reports paths and reasons for playlist problems. The exception confirmation binds that
list to the exact operation. Execution requires it before leaving those files in place while
applying the reviewed edits. Full Auto sends potential path changes with playlist references
or unresolved discovery to Review.

Review's manifest binds each line edit, original file object, and the digest of the new bytes.
`application/playlist_file_transactions.py` prepares verified backups, forward stages and rollback
stages. The `after` checkpoint of the existing file journal holds their exact identities. The
database already makes that checkpoint immutable and binds Undo to it. Recovery reconciles the
playlist before settling the parent audio outcome. An unexpected occupant or a changed backup must
be resolved before the operation can continue.

No playlist is replaced by bytes that name other files. An M3U file doesn't say which letters it
uses, so a change can make its other names read differently. BeatNeat therefore reads the new bytes
as it reads any playlist and compares every song line with the one it meant:

- **Preview:** `rewrite_playlist` refuses such a file, and the reason offers M3U8.
- **Write:** `prepare_playlist_swap` checks again before it stages anything
  (`require_changed_playlist`). Rename, tags, conversion, removal and the catch-up all pass there.
- **Other writers:** `reorder_playlist`, `relocate_playlist`, `PlaylistFiles.plan` and the saved
  rules use the same check (`require_playlist_songs`).
- **Proofs:** recovery and Undo compute an earlier change's bytes without this check, because they
  need exactly what was written then. A restored backup is not checked either.

Bulk Apply assigns a shared playlist to the last affected member and proves the earlier moves before
publication. That playlist changes once. Its participating members use the batch receipt for Undo.
Filename Rename keeps the same playlist evidence in `filename_playlist_checkpoints`. A `READY`
checkpoint binds every moved file and authorizes startup to finish publishing exact playlist bytes.
The filename receipt and its inventory projection commit together. Recovery preserves backups and
asks for attention when an interrupted rename lacks enough proof.

A whole-library Rename gives each album its own edit of a playlist that several albums name. The
edit is marked `shared` with the size and SHA-256 of the playlist as the preview read it, and holds
only that album's lines:

- The preview makes one album's version of the playlist at a time and keeps only its size and
  SHA-256, so its memory does not grow with the number of albums.
- Each album's Rename reads the playlist again just before it moves. It changes only its own lines,
  in the bytes the albums before it left. `domain/playlist_files.py` changes single lines and keeps
  the encoding, a byte-order mark, the line endings and every other byte.
- An Undo journals its Rename's own plan, as the database requires. When the playlist is still
  exactly what the Rename wrote, it restores the backup as usual.
- When other albums changed the playlist since, `undo_shared_playlist` reads their lines from the
  journal: the other albums of the same sealed preview (`rename_batch_receipts`) whose edits name
  the same playlist and preview copy. Only those lines may differ, each with its old or new text.
  With them at their old text, both the playlist and the backup must be the preview's copy. The
  Undo then stages the playlist as it is, with its own lines put back. With any other difference it
  finds its lines by the files they name, as described below.
- The evidence of that Undo binds the playlist it replaces and the rollback copy by content, and
  the staged copy by the size the Rename's own lines change. Before startup publishes such a staged
  copy, `require_shared_undo_stage` checks its bytes against the rollback copy.
- Each album backs up and stages the whole playlist. Its backup space is the number of albums
  times the playlist's size. Each album's plan counts it in `backup_bytes`, so the preview's
  forecast and the capacity check before each album cover it.

Artist names uses the same shared edits for its chunks (`application/run_playlists.py`):

- `plan_known_playlists` plans the exact lines from the playlists the last playlist check found.
  It looks them up by the songs' current paths and by the paths they left since that check
  (`inventory_path_history`), so an earlier run or Undo doesn't hide a playlist. It lists only the
  Kodi devices' playlist folders. Eight playlists are read at once (`ordered_reads`), and the
  changed paths are prepared once for all of them (`PlaylistChanges`).
- The confirmation binds each playlist's size, SHA-256 and lines. `RunPlaylists.split` makes the
  chunks: at most 64 songs, and no more than the file journal's size limits hold with their
  playlist lines (32,768 characters for a manifest, 65,536 for an event). A song joins a chunk
  when its own journal can hold every playlist that names it, with those playlists' earlier songs
  in the chunk. It never holds more than that, even when other songs are left out.
- `RunPlaylists.bind` plans one transaction's edits again just before it is written. With the
  lines this run already changed back at their old text, the playlist must be the preview's copy.
  Songs of any other playlist are left out. The last song a playlist names holds its edit, as in
  Bulk Apply. `IsolatedMetadataWriter` binds again for every retry round.
- Playlists that several chunks name are marked `shared`. `FileTransactionEventStore`'s
  `shared_playlist_lines` reads the other chunks' lines from the journal: the run in
  `bulk_write_runs`, its transactions' files and their committed manifests. An Undo without that
  link still works while the playlist is exactly as its transaction left it.
- A transaction with playlist edits keeps the backups of all its songs, whatever the backup
  setting says, because its Undo needs them.
- When a batch Undo stopped before it recorded its prepared copies, startup removes only copies
  with exactly the bytes that Undo would write again (`clear_shared_undo_stages`).

The Undo of an Apply, a Rename and both conversions decides for each playlist
(`PlaylistSwaps` in `application/playlist_file_transactions.py`):

- A playlist that isn't as the change left it gets only this change's lines back. `undo_own_lines`
  finds them by the file that goes, whoever changed the rest. Before startup publishes such a staged
  copy, `require_own_lines_stage` makes it again from the rollback copy.
- `PlaylistChanged` marks a playlist without any such line, or that is gone. The Undo
  prepares no copy for it, and its plan and journal keep it in `playlists_left`
  (`application/playlists_left.py`). The song and the other playlists go back.
- First `db/newer_playlist_changes.py` compares the playlist with what later changes of BeatNeat
  recorded, also a new order from the Playlists page. If one of them wrote it, the Undo asks for
  that change first. In the right order no line is lost.
- `leave_changed_playlists` looks again just before publication and when startup finishes an Undo.
  Another program may have saved a playlist meanwhile. `discard_left_copies` removes the copies
  prepared for it.
- These still refuse the whole Undo before anything changes: a playlist that can't be opened, a
  library folder that is away, and a saved copy that is missing or damaged.
- When startup puts back the songs of a stopped group whose playlists were never written, it never
  leaves a playlist by itself. A person decides.
- Results, Activity and the window take their words from `playlists_left` and
  `ui/playlists_left_words.py`.

Library Delete binds orphaned companions alongside the audio selection. It rechecks ownership
after the last selected owner is removed. On shares it keeps the exact verified recovery copy
and retires the source by identity. Locally it submits the verified private stage to the Recycle
Bin. Recovery uses the recorded backup and the same no-replacement promotion as Rename.
`application/removal_playlists.py` builds an exact removal plan for each affected track. The
removal and restore journals bind prepared playlist stages to the audio recovery copy. The receipt
records success only after both changes are verified.

`application/removal_playlist_undo.py` plans what an Undo does to a playlist that several removals
changed. `RemovalPlaylistUndo.plan` is the one rule for Activity, the tool pages and Duplicates.

- When the playlist is as this removal left it, the copy that the removal saved comes back.
- Otherwise the playlist is built from a saved copy and the changes that still stand, those of a
  Rename, an Apply or a conversion among them. It is used only when the same steps give exactly the
  playlist as it is now.
- For a substitution, the current size and SHA-256 must match the recorded result or connect
  to it through the before and after values of later journal entries. Replay must reproduce
  the current bytes when the removal is reapplied. A gap leaves the entire playlist untouched.
  Only a line taken out entirely can go beside one former neighbor (`put_song_back`, reported as
  `playlist_placed`). When a path disappears on Undo, all its entries follow the file back.
- When no neighbor is left, the song comes back and the playlist is left alone (`playlists_left`).
- `saved_elsewhere` (`db/newer_playlist_changes.py`) says whether another program saved the playlist:
  the journals of BeatNeat don't lead from what the change left to what it holds now. Then
  `application/playlist_versions.py` keeps that version for every kind of Undo, before the playlist
  changes, as the receipt of a playlist catch-up with the mark `kept`. `settle_version` closes the
  receipt before the prepared copies go, also at the next start. Undos that follow each other share
  one version.
- A playlist that can't be opened now is never left alone, because the song would have no second Undo.
  `PlaylistUndoWaits` stops the whole Undo before anything changes, and it is never a refusal that
  stands. `RemovalPlaylistUndo.waiting` looks at every playlist of a run first.
- A playlist that is taken between the copy of the song and its own replacement is tried again a few
  times. What still waits then, the next start finishes. What a person saved right after BeatNeat's own
  change stays, and the start completes the restore without touching it.
- The journal entry keeps the removal's own changes, which the database compares word for word. What
  a partial Undo does instead is in `playlist_undo`, and `undo_swaps` checks it against the removal.

Recycle Bin removal requires an explicit choice
when the original plan would edit a playlist, because Activity's combined Undo needs the verified
copy. Direct Duplicates and Unreadable previews approve the whole playlist plan up front. Their
inner Library calls consume the approved plan and advance it after each verified removal.
Direct Duplicates binds the retained audio payload hash and its saved Library folder to each
repointed entry. A permitted metadata carry can change tags while preserving that audio hash.
Startup requires the same audio proof before completing an interrupted repoint.

A removal or restore that ended before `removal_playlist_checkpoints` held its playlist copies moved
no audio and changed no playlist. Startup proves its copies with `unrecorded_playlist_stages`, as for
an Apply, removes them and records `FAILED`, so the playlist is free for the next removal or restore.
Any other file at such a name stays, and the removal stays pending.

A Rename that ended before its `PREPARED` checkpoint moved no song either. Startup proves its copies
the same way (`filename_playlist_recovery._unrecorded_copies`), removes them and records
`ROLLED_BACK`. Any other file at such a name stays, and the Rename needs attention.

Another program can save a playlist before startup finishes the change. `playlist_changed_elsewhere`
finds one that is neither side of the change:

- Startup never touches that playlist. It settles the proven audio and the other playlists.
- The last event's `playlists_left` names it. The event keeps the exact plan, as the database's
  trigger requires.
- The prepared copies beside every playlist go before that last event. While another program holds
  one, the change stays open and the next start removes it.
- A later restore follows the rule above: that playlist stays as it is, and the others get their
  lines back.

Tag changes, Renames and conversions use `application/kept_playlists.py` for it, in the running
program and at startup:

- `settle_or_keep` settles the playlists that are still the change's own. It proves the backup of
  each one that another program saved, leaves the file, and records it in `playlist_versions_kept`.
  The change's own journal closes as usual.
- A playlist that is gone, one that can't be read and a backup that isn't proven keep the change
  open, as before.
- An Undo that startup finishes names such a playlist in its own entry (`playlists_left`), as every
  Undo does. `take_undo_back` settles the playlists of an Undo that failed and records the others in
  `playlist_versions_kept`. A playlist that is gone stays gone, as in every Undo.
- A Rename that an earlier version stopped for good ends in `close_renames_with_saved_playlists`,
  with the resolution `playlist_saved_elsewhere`. A stopped tag change is judged again by
  `_recheck_saved_playlist`.

Review Apply, Bulk Apply and Rename hold any playlist still owned by an interrupted removal.
Tool-planned duplicate batches refuse affected selections until their top-level confirmation can
bind the evolving playlist state.

The tag editor uses `automation/tag_editor.py` for the editor and spreadsheet import.
A preview captures exact source identities and seals a canonical manifest for each changed file.
`TagPatch` limits the writer and the tag preservation check to the confirmed fields. Sources keep
their paths. The preview expires after 20 minutes. Apply rechecks source bytes, field policies,
the available root and recovery capacity before it binds decisions and execution snapshots.
Migration `0116_tag_editor_authority` checks the patch's manifest identity against its transaction-only
Review decision. Review's existing executors handle the write, compensation and one Undo.
The interactive preview and Apply can be called directly through the desktop, API, MCP or CLI.

A larger edit (more than 256 tracks, up to Unlimited) uses `automation/tag_editor_batches.py`:

- `library.tags.batch.preview` stores the selection beside its run (the run's arguments stay
  small) and plans each chunk of 256 tracks with the same `_prepare`. The plan is kept under the
  selection, so Continue after a pause or an interruption plans only the chunks left.
- The finished plan's header binds every chunk's digest into one confirmation ID.
- `library.tags.batch.apply` claims the confirmation once, checks every track again and writes
  each chunk as one bulk transaction recorded in `bulk_write_runs` under the edit's first run.
- `library.tags.undo` reverses every chunk through `chunked_runs.undo_run`; Activity folds the
  chunks into one Tag editor row.

For finished songs, `library.tags.release.preview` freezes either the selection or the Library
in the same run store. `application/release_fill.py` joins the applied release evidence used
by Rename to the saved disc title and sort name planners. The request cannot supply field
values. A release-only `TagPatch` restricts the native writer and its preservation check to
those empty fields. The approved decision identifies the saved evidence. Only the new
confirmation and its per-song authorization permit a write.

`automation/release_fill.py` checks the backup policy and remaining space before the first
write, then checks the approval, proposed values and exact source again. Each song uses the
metadata executor, projection and configured backup retention. The original run owns all
receipts, including after Continue. Activity counts the entire group even when its first
receipts are outside the recent History window. With retained backups, grouped Undo names
later edits and unavailable backups, then continues. A completed journalled Undo removes
that transaction from subsequent attempts. Other recovery errors still stop Undo.

On Windows, Fill, its Undo and letter repairs wait up to two seconds when a sharing or lock
violation blocks the initial file check. Each probe closes its handle. The usual source,
receipt, authorization and backup checks still follow. The wait never replays a transaction.

Preview reads native fields before binding one digest per proposed addition. Apply repeats
the evidence and exact source checks. A pending approval excludes the song at preview,
confirmation and binding. In-place Fill and its Undo can keep the current fingerprint and
open proposals through `InventoryRepository.project_unchanged_audio` only when the existing
inventory and run match the previous source. No approval is transferred.

One recovery slot is checked before planning. Full backups consume the actual file and byte
budget. A deferred suffix has its own read-only paging ID. Database history reserves one
temporary original at peak size and rechecks capacity if a copy has to stay. Busy songs are
reported individually. An offline drive or a recovery problem pauses at a song boundary.

The spreadsheet import's summary (`application/tag_import_summary.py`) is built by the preview,
kept beside its confirmation, finished by Apply and recorded as a `tool_run` Activity row.

Reviewed synced lyrics bind the exact content and destination to the lyrics confirmation.
The companion journal binds an approved Review snapshot. Creation records its intent, verifies a
private stage, and publishes without replacement before writing the audio tags. Restart can
reverse an exact publication if the tag write never committed. Undo verifies both artifacts
and keeps a recovery copy before retiring the created lyrics file.

Manual cover writes use the same creation journal for Folder originals and optional back or disc
images. A Cover Art Archive release labels its main back image and classifies disc images as
Medium. Disc numbering comes from an explicit image comment matched to the track tags. Each
creation binds its exact source bytes, path and artwork-only approval. [Cover Art Archive API](https://musicbrainz.org/doc/Cover_Art_Archive/API), [Image types](https://musicbrainz.org/doc/Cover_Art/Types)

<details>
<summary><strong>Local lyrics</strong></summary>

`automation/local_lyrics.py` accepts the exact scanned song. An import requires a user-selected
sibling. `application/local_lyrics.py` checks the name, competing owners, file identity and
UTF-8 text. A BOM is accepted on input. `audio/local_lyrics.py` uses the preservation snapshot
to distinguish versions and protect occupied or opaque slots. Timed lines remain text in the tag.
Import preserves headers (`ti`, `ar`, `al`, `au`, `by`, `length`, `offset`, `re`, `ve`, `tool`),
`[#:` comments, blank lines and consecutive cues after BOM and newline handling.
Imports use the Tag editor's backup, approval, projection and Undo. The preview records the
companion evidence and origin. The editor and local workflows cannot spend each other's receipts.

An export binds the chosen text, owner, roots, output and expiry in a single-use preview.
`application/lyric_exports.py` records intent, stages UTF-8 bytes, verifies an independent
backup and checks the song and the free destination again. A no-replacement move publishes the
exact stage. Recovery checks journal phase and identity without repeating the move or removal.
Undo requires the recorded file number, size, modification time, digest and verified backup.
Preview and execution check the open song against its name and, on a separate recovery
drive, compare two readings of the nearest existing folder. Missing or unstable file
numbers stop the export before intent. Each new file still needs its own proof.

Intent names the stage. Prefer the recovery folder on the same volume. Cleanup requires
the recorded stage identity. Recovery checks the drives and the song folder before and
after inspecting the files. An unavailable path defers the decision. An ambiguous publication
enters `RECOVERY_REQUIRED` and other work can proceed. Closing it from Activity records
`KEPT` for that exact event index. This terminal decision never moves or deletes a file.

`application/lyric_export_rename.py` proves each unchanged exported companion before Rename
and its Undo. It preserves the file number and records the new name in the Rename receipt's
database transaction. Automatic following requires a move within the original root and volume.
A pre-existing text file stays out of this path. The explicit album documents option and the
usual matching of timed files retain their own rules. An already undone export can be omitted
from Rename Undo only with a matching journal chain and two empty names.

Turning off copying leaves existing receipts active. Rename checks the journal only when
a song can move and its folder contains a matching `.txt` or `.lrc`. One indexed query per
plan skips further lookups when no exports are active. Preflight checks again independently.
Full Auto checks for a possible text export only for a moving candidate with a matching
`.txt` in the folder listing. The move and its Undo name
exports they leave behind. A changed or missing export stays out of the reversal plan.
The same applies when an interrupted export Undo needs review or has been closed as
`KEPT`. A completed Rename Undo takes precedence over further companion checks.
Playlist changes use the same receipt. Apply and Bulk Apply retain their own companion
rules. An earlier file found through Apply history is display evidence only.

</details>

<details>
<summary><strong>Reviewed lyrics</strong></summary>

`automation/lyrics_operations.py` caches a preview for 20 minutes. The confirmation binds the
canonical manifest, LRCLIB record, inventory row and expiry. Execute rechecks the file identity,
library boundary and recovery folder before recording the manual decision and its exact
execution snapshot. Migration 0105 adds `review_decisions.proposed_lyrics` and the SQLite checks
for manual approval and exact lyrics in plain or compressed journal events.

The lyrics-only manifest keeps the source path and uses the regular file transaction and Undo.
The format writers verify an ID3 USLT frame, Vorbis LYRICS comment or MP4 lyrics atom on the staged
copy. The source must have an empty lyrics slot, and the staged audio and other tags pass the
existing preservation checks. The file backup is retained for Undo.

`automation/lyrics_batch.py` reuses this preparation with the shared LRCLIB gateway. The
operation run keeps the original scope and settings. Lookup reads inventory pages in ID order
up to the initial high-water mark and checkpoints completed work in the provider cache. A group
seals after 16 matches or at the end of the lookup. New inventory beyond the high-water mark
needs a fresh lookup. An interrupted provider lookup leaves its track ready for Continue.

The 20-minute batch confirmation binds the ordered manifests, provider and inventory IDs,
sidecar plans and run identity. Execute revalidates every item before binding the new Review
decisions in one database transaction. A group of multiple files uses
`BulkMetadataMutationExecutor`; a one-file group uses the standard file journal. Companion
publication, compensation and startup recovery use each member's durable operation ID.
Individual members of a multi-file lyrics batch are excluded from standalone Undo.

</details>

<details>
<summary><strong>Artist sort names</strong></summary>

With `fill_missing_sort_names` on, `application/sort_names.py` reads the candidate's own
identification run for this file, recording and release. The recording and the selected
release supply independent `artist_identities` in the saved provider result. Each must have
one credit matching both the written name and the artist's main name, ignoring case,
punctuation and accents. Exactly one artist ID must match after the ordinary release
identity plan. Missing evidence, a locked album or a different edition skips the addition.
Apply makes no request and never substitutes another run. The Full Auto planner checks
eligibility only after the ordinary approval has already triggered a tag write.

With the setting enabled, explicit Identify and Deep Research can refresh the leading
proposal's recording page after ranking. Only a saved page with the matching release
and missing credit fields qualifies. The original evidence stays intact. A separate
`sort_names` result records the selected release's credits or an outage. The worker clears
the manual request when the selected song finishes. Automatic processing and Full Auto
never request this refresh. Disabling the setting adds no saved credits.

For finished songs, `finished_sort_names` binds the decision to its inventory row,
candidate, recording and release. Only a missing credit can come from a newer completed
run on that same song, recording and release. This planner never clears a sort name.

`ManagedID3Values.sort_names` binds the evidence, additions and skips to the manifest.
Omitting the optional plan preserves earlier documents and confirmation IDs.
`audio/sort_names.py` checks for existing fields and aliases before compilation cleanup,
including opaque `XSOP` frames and secondary APEv2 keys. An album write that already
clears every stale Various Artists sort can fill that slot. The preview shows one name
as `cleared_album_artist_sort`. For repeated or padded values, `cleared_album_artist_values`
binds all original spellings, spaces and counts. The staged tag must match before cleanup
and the field must be empty before addition. Every added spelling is verified after saving.
MP3 and MP2 use `TSOP` and `TSO2` with ID3v2.3 or v2.4, preserving an existing version.
An untagged file gets the same first ID3 version as an ordinary Apply. M4A and MP4 use `soar` and `soaa`. FLAC, Ogg Vorbis and Opus use
`ARTISTSORT` and `ALBUMARTISTSORT`. Other formats are unsupported. These additions do
not change the existing backup and Undo policy.

</details>

<a id="separate-song-artists"></a>

<details>
<summary><strong>Separate song artists</strong></summary>

With `fill_missing_song_artists` on, `application/song_artist_credits.py` checks the ordered
recording identities in the saved MusicBrainz result. The credited names and join phrases
must reproduce the complete credit. For older results the known joins must fit each gap
exactly. Never derive an identity by splitting the display string. The approved recording,
release, album, final Artist and ordered artist IDs must agree. A guest removed by
`primary_only` can therefore prevent a list. Each of 2 to 32 names needs a unique artist
ID. A credited spelling can differ from the artist’s main name. The preview explains
the difference. A Various Artists placeholder, ambiguous tag or missing identity prevents
a new list. Reject line and paragraph separators in a name. Keep formatting marks such
as a Persian half-space. No lookup runs during Apply or Fill.

`application/song_artists.py` checks the file's exact list and ordered IDs against an earlier
committed approval for this song that has not been undone. Keeping the artist or changing
the album later does not erase that evidence. A new recording credit can change the list's
spelling without changing IDs. Keeping the album prevents a new list but still allows
removal of a proved list when the IDs change. Picard also writes `TXXX:ARTISTS`.
The frame name alone never proves an earlier approval. Treat `TXXX:Artists` and
`TXXX:artists` as personal lists. They stay in place even if the names and IDs
match an earlier credit. A personal list never holds up Full Auto. Fill for a finished song
checks the actual IDs and empty list again before writing. It never replaces an existing
list or writes artist IDs. For an unchanged list the preview distinguishes Keep Artist
from competing artist data in a second tag, such as APEv2 on MP3 or ID3 before FLAC.
It shows the existing names with the reason.

`ManagedID3Values.song_artists` carries the optional `SongArtistPlan` in the confirmation.
Omitting the plan preserves older manifests. A replacement or removal binds `previous`,
`previous_ids` and `previous_decision` and retains the verified original for Undo under
both backup policies. A new list follows the normal policy. `audio/song_artists.py`
checks the native tag before writing and verifies the list, displayed credit and IDs
on the staged file. The album artist is independent.

On MP3 and MP2, `keep_artist_list_version` records the `fill_missing_song_artists`
setting (`mutation_plan.keeps_id3v24`) independently of `SongArtistPlan`.
`song_artists_id3v24` has no part in it. Bind this flag in the confirmation and
check the setting again before writing. With it on, every write to an ID3v2.4 file
keeps that version, including edits to solo songs without a list. Covers, musical
tags, ReplayGain, leveling and trim use the same check when saving ID3. This flag
grants no authority to edit a list.

The list itself needs no flag. `id3_writer._safe_output_version` keeps any v2.4 tag that
holds several separate artists (`song_artists.holds_separate_names`), as it does for TMOO
and TMCL. ID3v2.3 keeps the names separate in the file too, but some servers then combine
them into one artist. A list of album artists (`TXXX:ALBUMARTISTS` or `TXXX:ALBUM ARTISTS`)
counts as well. Several values in TPE1 or TPE2 don't. The check looks at the tag being
written, so an edit that removes the list saves ID3v2.3 as before. An album can therefore
hold both versions.

On ID3v2.3, check the recording credit first. Fill counts a solo song as unchanged
(`single`). Only a collaboration can get the `id3v23` reason. If Apply would replace
or remove a proven `TXXX:ARTISTS` list in ID3v2.4, it removes the old list in ID3v2.3
without adding a new one. This includes a new credited spelling with the same IDs.
The plan records `status=cleared` and `native=id3v23`. Undo restores the old list.

With `song_artists_id3v24` on as well, a plan that adds or replaces a list can move the tag to
ID3v2.4:

- `SongArtistPlan.switch_from` is `id3v23`, or `untagged` for a file without an ID3v2 tag.
  `native` stays the version the file has. Omit the key when there is no change, so earlier
  confirmation identities stay the same.
- `audio/id3_version.can_switch` tries the whole tag in memory while planning. A tag with
  unknown or damaged frames, or a date without one exact ID3v2.4 form, gets `id3v23_kept`.
- A text, comment, lyrics or link frame without a value comes along as raw bytes. Only its
  header follows ID3v2.4, and zero padding goes, because ID3v2.4 reads it as more values.
- `switch_to_v24` changes the loaded tag before the writer sets its fields. TYER, TDAT and TIME
  become TDRC, TORY becomes TDOR, IPLS becomes TIPL, and MusicBrainz IDs joined with "/" become
  separate values. Every other frame stays as stored.
- It returns the snapshot the staged copy must match. The check fails if anything outside
  those frames differs from the source. The rehearsal uses the same steps.
- `backup_policy.requires_review_backup` keeps the original under both backup policies. Fill
  releases its backups as one run, so with history only it plans `id3v23_backup` instead.
- The staged and the written file must read back as ID3v2.4 with the exact list, credit and IDs.

When `fill_missing_song_artists` is off, omit the flag to preserve earlier confirmation
identities.
The default ID3v2.3 save uses NUL separators for existing values. Other reasons to
retain ID3v2.4, including a mood tag or a sort name plan, still apply.

| Format | Separate names alongside the usual Artist tag |
|---|---|
| MP3 and MP2, ID3v2.3 | Remove only a proven, outdated list. Add a list only with the confirmed change to ID3v2.4. Keep the slash separator for MusicBrainz IDs. |
| MP3 and MP2, ID3v2.4 | One `TXXX:ARTISTS` frame with multiple text values. Keep the tag version. |
| FLAC, Ogg Vorbis and Opus | One `ARTISTS` comment per name. |
| M4A and MP4 | One `----:com.apple.iTunes:ARTISTS` item with multiple UTF-8 values. |

To repeat the [player checks](../user-guide/review-and-apply.md#save-each-song-artist-separately),
run `uv run python scripts/song_artist_samples.py NEW_FOLDER` with ffmpeg on PATH.
Import each set into a fresh test library. The ID3v2.3 samples in both sets have
no list. Check the links to both artists and the guest’s page, as well as the
displayed credit. Navidrome 0.65, Kodi 22, Music Assistant 2.11 and Emby 4.10
can already split a credit containing “feat.” without the list. Emby reads only
the first name of the list in M4A files. Jellyfin 12.4 needs **Prefer non-standard
artists tag** enabled for the library. Plex ignores the list.

Jellyfin and Music Assistant need the uppercase ID3 frame description. With
ID3v2.3, a joined string can leave Navidrome and Jellyfin with one combined
artist. Review and Fill explain why BeatNeat skips the list.

</details>

<a id="recording-conductor"></a>

<details>
<summary><strong>Recording conductor</strong></summary>

`application/conductor.py` reads [saved performance credits](providers-and-network.md)
for the exact recording. Manual Apply requires the current approved decision and its
completed identification run. A direct values approval supplies no conductor. The
independent `fill_missing_conductor` setting defaults off. Apply and Fill previews and
writes do not request credits.

The separate [Research conductors](../automation/tags-names-and-identifiers.md#research-conductors)
action runs `automation/conductor_research.py`. It pages through current Library rows,
uses pending manual approvals or the effective applied decision and excludes direct
values. A database-only count skips current typed answers, even an explicit absence of a
conductor or a conflict. The confirmation binds the selected scope, missing recording
IDs, work lookup policy and provider settings. A change requires a fresh count.
`db/conductor_research.py` keeps the latest count for each scope as digests in
`app_settings`. Confirmation atomically consumes that count before any lookup.
An unused count expires in one hour. A permanent HTTP 404 or 410 stores a separate
retirement marker for the MusicBrainz recording cache lifetime. An outage never
retires a recording. Current typed evidence takes precedence over that marker.
Research counts distinct retired recordings. Apply and Fill count affected songs. Each
response uses the shared MusicBrainz work gateway and cache. Only the confirmed refresh
can request performance roles again when an older, unexpired answer lacks them.
Stopping retains each completed response. A new count skips it. Research never grants
authority to change tags.

For a finished song, `application/release_fill.py` selects the last applied approval
that has not been undone. A pending approval blocks Fill. The album, disc and track
must still agree with the file and inventory, as must any recording and release IDs
in the tags. A Full Auto choice also needs one of these checks.

- An AcoustID result on the same fingerprint meets `FINGERPRINT_MATCH_MINIMUM_SCORE`
  and identifies only this recording. A competing strong match rules out this proof.
- The album, disc and track saved before the exact Apply must match this recording
  uniquely on the complete saved release. A position written by Apply cannot prove
  itself. The original year must match the release date unless the original release ID
  matches. Conflicting album, release group, recording or track IDs rule out this proof.
  Only a complete single-disc edition can supply an absent disc number. An untitled
  disc is eligible.

For each page, Fill checks applied recording IDs against the typed MusicBrainz credits
in batches. Without an approval and current evidence, the conductor alone cannot
trigger a file read. Other requested fields remain eligible. This check only filters
the preview. Confirmation still rechecks the approval, file and recording proof.

The `conductor_only_manual` option in [the Fill preview](../automation/tags-names-and-identifiers.md#fill-missing-disc-titles-sort-names-and-artist-lists)
can exclude even a proved automatic choice. It does not restrict other fields.

`application/conductor_names.py` takes the first available spelling in this order.

1. An override for the linked artist ID.
2. An override without an ID whose `artist_spelling_key` matches the main or credited name.
3. One library spelling for this artist ID.
4. The MusicBrainz artist name. If it uses mostly another script and the credited name
   uses mostly Latin letters, use the credit.

Conflicting names at the winning step prevent the addition. A different credited
spelling stays visible in the preview. `ManagedID3Values.conductor` carries the
`ConductorPlan` with the decision, recording, evidence digest, spelling and native
format. Disabled manifests omit the field. For Fill the exact value also has to match
the release patch. Recheck the approval, evidence, spelling, settings and source
before executing the confirmed write.

Only a skipped `conflict` plan can carry a specific conflict code. A medley takes
precedence over multiple work links. Repeating the same link cannot establish a
second work or a second conductor. File conflicts name a known field without
exposing custom text. Older documents without a conflict code remain readable.

`audio/conductor.py` refuses occupied, ambiguous and alternate fields and verifies the
staged native value. These additions follow the existing backup policy. Full backups
allow Undo. Database history alone cannot restore the file.

| Format | One empty field |
|---|---|
| MP3 and MP2 | `TPE3` in ID3v2.3 or ID3v2.4. Preserve other role pairs. One conductor fits both versions. The separate artists option keeps an existing v2.4 tag. Otherwise the usual writer rules apply. |
| FLAC, Ogg Vorbis and Opus | One `CONDUCTOR` comment. |
| M4A and MP4 | One UTF-8 value in `----:com.apple.iTunes:CONDUCTOR`. |

</details>

<a id="recording-orchestra-and-soloists"></a>

<details>
<summary><strong>Recording orchestra and soloists</strong></summary>

`application/classical_credits.py` plans the orchestra and the soloists with the conductor's
rules. `check_approved_recording` in `application/conductor.py` is shared, so the approval,
the finished-song checks and the Full Auto proof are the same. The settings
`fill_missing_orchestra` and `fill_missing_soloists` default off and are independent.

`providers/musicbrainz_works.stored_credits` reads the same validated
`performance_roles_v1` answer as the conductor, so Research conductors refreshes all three.

- **Orchestra:** the `performing orchestra` relationship, or an `instrument` or `performer`
  relationship whose artist type is Orchestra. Two orchestras (`orchestras`), a repeated
  credit (`duplicate`), a qualified credit (`qualified`), a partial span, a medley or two
  works are conflicts.
- **Soloists:** `instrument`, `vocal` and `performer` relationships of a person (or an
  artist without a type), on a classical recording only. Choirs, groups and orchestras are
  left out. The role is named like
  Picard's performer credits ("guest cello", "soprano vocals", "piano and harpsichord"); the
  attribute `solo` is dropped. Identical credits count once. A role with parentheses
  (`roles`) or more than 32 soloists (`many`) is a conflict.

`classical_credits.is_classical` keeps pop and rock musicians out: the same saved answer
must name a conductor or an orchestra (`CreditEvidence.ensemble_led`), or one of its work
composers must be a classical composer (`credit_model.classical_composer` with
`credit_model_composer_names`). Otherwise the plan is `not_classical`. The composers come
from the same cache row as the roles, so a refresh changes the evidence digest too.

Each name takes the conductor's spelling rule (`conductor_names.credited_spelling`).
`domain/classical_credits.CreditPlan` carries the role, status, native format, existing
values, approval, proof, evidence digest, artist IDs and values. `ManagedID3Values.orchestra`
and `ManagedID3Values.soloists` bind it to the manifest; disabled manifests omit them.
A Fill patch uses the fields `orchestra` and `soloists` with exactly the planned values.

`audio/classical_credits.py` refuses occupied, ambiguous and alternate fields and verifies
the staged values. A planned soloist addition keeps ID3v2.4 (TMCL needs it), and the
involved-people check expects exactly the planned musician pairs in the empty TMCL.
`id3_writer._safe_output_version` keeps any v2.4 tag that holds TMCL, as it does for
TMOO, so a later write never moves musician credits into ID3v2.3. Fill checks the 10-byte
ID3 header (`soloists_need_id3v24`) before its database filter, so an ID3v2.3 file reports
`id3v23` instead of asking for research.

| Format | Orchestra | Soloists |
|---|---|---|
| MP3 and MP2 | One `TXXX:ORCHESTRA` value, ID3v2.3 or ID3v2.4. | One `TMCL` frame, one pair per soloist, ID3v2.4 only. ID3v2.3 has no musician-credits frame, so the plan stops with `id3v23`. |
| FLAC, Ogg Vorbis and Opus | One `ORCHESTRA` comment. | One `PERFORMER` comment per soloist, "Name (role)". |
| M4A and MP4 | One UTF-8 value in `----:com.apple.iTunes:ORCHESTRA`. | One UTF-8 value per soloist in `----:com.apple.iTunes:PERFORMER`. |

An existing `ENSEMBLE`, `PERFORMER (orchestra)`, an orchestra pair in TMCL, TIPL or IPLS,
a known TXXX or Vorbis alias (`alias_<label>`, shown as `TXXX:SOLOISTS` or `SOLOISTS`), an
IPLS frame in an ID3v2.4 tag, an APEv2 credit or a differently cased freeform keeps its
value and is named in the preview. Raw custom keys are never shown.

</details>

<details>
<summary><strong>Classical tag plan values</strong></summary>

`ManagedID3Values.classical_tags` carries exact work, movement name and movement number when a
classical plan supplies them. The values enter the canonical manifest and its confirmation ID.
Older manifests without the optional values retain their encoding and identity.

When `classical_work_tags` is enabled, the desktop and shared automation Apply planners use
`application/classical_work_tags.py` to read cached work evidence for the immutable manual
approval's recording ID. Single and bulk manual previews bind the resulting values. Full Auto and
direct values approvals omit this enrichment. The desktop requires confirmation when a plan
carries these fields, including when immediate Apply is enabled.

The staged writers verify these values for ID3, Vorbis comments (including OpusTags), APEv2 and MP4.
The ID3 writer preserves any existing movement total in `MVIN` and keeps the `TIT1` content grouping.
WMA refuses a plan carrying movement tags. Audio payload and unrelated tag checks still apply.
The file inspectors read these fields for the desktop Apply table when its manifest includes a
classical plan. See the [Picard format tag mappings](https://picard-docs.musicbrainz.org/en/latest/appendices/tag_mapping.html).

</details>

<details>
<summary><strong>Visible path components</strong></summary>

- `domain/naming.py` `visible_path_component` writes each leading "." of every rendered path
  component, and of a kept filename, as U+2024 ONE DOT LEADER (a name starting with "." is hidden
  on a NAS and from Plex). Example: `.38 Special - Hold On Loosely.mp3` becomes
  `<U+2024>38 Special - Hold On Loosely.mp3`.
- Keep Current paths and the `build_collision_safe_mutation_manifest` fallback use
  `with_visible_filename`.
- `mutation_plan._validate_target_relative_path` refuses a hidden target file name. Folders are not
  judged by that rule, since a kept current folder is not rendered.

</details>

<details>
<summary><strong>File spelling of titles</strong></summary>

`metadata_comparison.drops_only_title_styling` recognizes a proposed title that differs from the
file's only by styling: all-lowercase, or spaces or punctuation removed or written as a space.
`_without_title_filler` first cleans empty brackets, edge padding and one trailing period.

- It sits behind `keeps_file_spelling`, `with_file_spelling` and `metadata_change_proposed` with
  `title=True`; `spelling_dropped` names what research drops, for the Review phrase and Full Auto's
  warning.
- Every title write passes `title=True`: the Review projection and `_default_approval_values`,
  `approve`, the identity route and the verified-as-is check, the lock and kept-field reports, and
  the desktop Apply. Artists pass `credit=True`; albums pass neither.
- An external estimate of Full Auto's tier should ask
  `metadata_change_proposed(current, proposed, title=True)` for a title write.

</details>

<details>
<summary><strong>Filename collisions</strong></summary>

- `_filename_collision(path, occupant, fingerprint=)` only reads: stat, `_sha256_file` when sizes
  agree, `audio/id3_writer.py` `mp3_audio_payload_length` / `mp3_audio_payload_digest` when payload
  lengths agree, and both inventory fingerprints.
- `_report_filename_collision` adds `skipped_occupied_destination`, `filename_collision` and the
  `_filename_collision_warning` text to `execute_review_apply` and
  `_execute_full_auto_single_rewrite` results.
- `preview_review_apply` adds `filename_collision`; `_build_bulk_plan` returns (source, occupant)
  pairs for `filename_collisions`; `_apply_full_auto_filename_only` returns `filename_collision`
  for an occupied target.
- Full Auto copies it to the item (`requires_attention`) and counts `filename_collision_count`.
- External clients can read `filename_collision` instead of parsing warnings.

</details>

<details>
<summary><strong>Undo stage cleanup</strong></summary>

`metadata_mutation.MetadataMutationExecutor.undo` binds the safety copy to the operation
before recording intent. An existing `.undo-safety` with different bytes selects the same
operation's `.undo-spare` beside the backup. An exact existing copy still requires a new
check of the current track. If another file takes the chosen name, Undo stops and names it.

All six Undo and rollback copies made by `_durable_copy` require a vacant destination at
publication. Outside Windows they use `database_maintenance.publish_new_file` to support
folders without hard links. Undo checks the stage against the original before restoring it. On failure,
`_discard_own_copy` tries up to four times to remove a locked stage. Each attempt uses
the same handle checks to verify the file identity and the original bytes again. A changed or
replaced stage stays in place for inspection.

</details>

<details>
<summary><strong>Roll-forward of committed Apply writes</strong></summary>

A write whose bytes reached the destination but whose commit was not recorded is rolled forward,
never rolled back (`application/metadata_mutation.py`, `application/file_recovery.py`).

- `_retry_access_denied` retries the promoted file's `_fsync_file` and `_identity` five times on
  `PermissionError`.
- `apply()` tracks `promotion_intended`. On an access error with no unresolved exchange after
  `PROMOTION_INTENT` it calls `_roll_forward_in_place`, which runs
  `file_recovery.roll_forward_file_apply(store, operation_id)` and returns the receipt. A failure to
  record the commit is raised, never rolled back.
- `roll_forward_file_apply`:
  1. takes the last operative checkpoint (`_roll_forward_checkpoint`: the latest event
     `RECOVERY_REQUIRED` without `recovery_resolution`, or `RECOVERY_INTENT`; checkpoint
     `PROMOTION_INTENT`, `TARGET_PROMOTED` or `SOURCE_REMOVAL_INTENT`);
  2. proves `_apply_write_is_complete` (sizes first, then `_identity` of the destination with path,
     backup and any staged copy; a move needs `source_removal_authorized` and its source gone) once
     before and once after appending `RECOVERY_INTENT`;
  3. removes a staged after-bytes link (`_remove_verified_copy`);
  4. calls `dispose_rollback_copy(source, before)`;
  5. appends `FILESYSTEM_COMMITTED` with the checkpoint's payload and `filesystem_committed_at`.
- `file_apply_write_is_complete(events)` is the read-only check.
- `recover_file_transactions` runs the roll-forward over `list_attention()` after its usual loop
  (`FileRecoverySummary.rolled_forward`, `rollback_copies_kept`;
  `TransactionRecoverySummary.file_rolled_forward`, printed by `cli._start_writer_lease`).
- `RecoveryAttentionService.inspect` marks such a head (`_file_write_is_complete`: stage
  *Committed write not recorded*, severity `attention`, a reconcile option), and
  `reconcile_inventory` rolls it forward before projecting (`_rolled_forward_item`).

</details>

<details>
<summary><strong>Rollback copies</strong></summary>

- `dispose_rollback_copy` hashes `.<name>.rollback` with `_content_digest` (the copy has no media
  suffix, so `SourceIdentity` cannot describe it) and removes it with
  `remove_verified_file_by_handle` and `_descriptor_matches(before)`. It returns `absent`,
  `removed` or `kept`.
- `_classify` disposes of it for every `RECOVERED_COMMITTED` Apply (`_committed`).
- `_rollback_apply` restores through `_restore_from_backup`, which first verifies the backup and
  disposes of its copy when the rename fails.

</details>

<details>
<summary><strong>Artwork transaction roll-forward</strong></summary>

`application/artwork_mutation.py`, `application/artwork_recovery.py`:

- The same access-denied retry applies (`ArtworkMutationError` caused by a `PermissionError`).
- `_roll_forward_promoted` commits on `_is_filesystem_access_failure` when the source holds exactly
  the staged content, the backup the original, and no stage is left
  (`PROMOTION_INTENT` -> `FILESYSTEM_COMMITTED`).
- `roll_forward_artwork_apply(store, operation_id)`:
  1. takes the last operative checkpoint (`_roll_forward_checkpoint`: the latest
     `RECOVERY_REQUIRED` without `recovery_resolution`; checkpoint `PROMOTION_INTENT`);
  2. proves `_artwork_write_is_complete` (sizes, then `_same_content` of the file through
     `_retry_access_denied`, the backup and any staged copy) before and after appending
     `RECOVERY_CLEANUP_INTENT`;
  3. disposes of a staged after-bytes copy (`_dispose_staged_copy`, verified handle);
  4. appends `FILESYSTEM_COMMITTED` with the checkpoint's payload.
- `artwork_apply_write_is_complete(events)` is the read-only check.
- `recover_artwork_transactions` runs it over `list_attention()`
  (`ArtworkRecoverySummary.rolled_forward`, `TransactionRecoverySummary.artwork_rolled_forward`,
  printed by `cli._start_writer_lease`). `_classify` / `_classify_intent` compare content and
  never classify a `ROLLBACK_INTENT` head that was not promoted.
- `ArtworkTransactionEventStore.append_in_session` allows `RECOVERY_REQUIRED` ->
  `RECOVERY_CLEANUP_INTENT` for an unresolved apply (`_recovery_recheck`); the SQL trigger
  `artwork_transaction_event_insert_guard` carries the same clause (migration
  `0057_artwork_recovery_roll_forward`).
- `ArtworkProjectionService._project_atomically` and `_superseding_operation`, the executor's
  post-promotion check and `promoted_bytes_are_known` compare content.
- `RecoveryAttentionService` marks a provable cover head (`_artwork_write_is_complete`,
  `_from_artwork(write_complete=)`) and reconciles it (`_rolled_forward_artwork_item`).

</details>

<details>
<summary><strong>Write readiness</strong></summary>

`application/write_readiness.py` is the shared, read-only "will the writer accept this file?"
check used by bulk planners and previews:

- `damaged_source_refusal(state, findings)`: the stored audit through `domain/source_damage`, no
  I/O.
- `media_write_refusal(path)`: the format writer's own source preconditions
  (`id3_writer.require_id3_writable` for MP3/MP2, `MediaBackend.require_writable` for the other
  containers).
- `staging_refusal`: turns the tag-write rehearsal's errors into
  `WriteRefusal(reason="not_writable_staging", predicted=True, field=, cause=, preservation=)`.
- `path_refusal`, `planned_path_refusal`, `manifest_path_refusal`: reason `not_writable_path`,
  with `WriteRefusal.path_limits`.
- `write_refusal(path, integrity_state=, integrity_findings=, values=, rehearse=, target=,
  backup_root=, max_path=)`: all of them, damage first and the rehearsal last.
- `apply_write_refusal(path, values)`: the preconditions plus `staging_refusal`, for a Review
  Apply.
- `identity_write_refusal(path)`: the write that keeps every value (`current_values(metadata)`).
- `stored_integrity(session_factory, record_ids)` batches the stored audits;
  `WriteRefusal.document(path)` is a planner's `refused` item.
- `WriteRefusedError` (a `MetadataMutationError`) is raised at execute time;
  `automation/api.media_write_error_detail` adds `error` `write_refused` and `write_refusal`.

Callers: `ArtistNameOperations._plan_file` (before it builds a `FilePlan`), the release-ID,
credits and comment-frame planners (the credits, release-ID and artist-name planners pass their
values and `UserSettings.rehearse_tag_writes`),
`AutomationService._predicted_write_refusal(manifest)` in `preview_review_apply` /
`execute_review_apply`, Full Auto (see "Predicted write refusals" under [Full Auto, tranches,
batches and operation runs](full-auto-and-runs.md)) and the desktop Apply
preflight (`FileApplyPreflight.write_refusal`, `_on_file_preflight_finished`).

Tests: `tests/unit/application/test_v0748_write_readiness.py`,
`tests/unit/automation/test_v0756_apply_rehearsal.py`, `tests/ui/test_v0756_apply_rehearsal_ui.py`.

</details>

<details>
<summary><strong>Tag-write rehearsal</strong></summary>

`id3_writer.rehearse_id3_write(source, values)` predicts whether an ID3 write will verify:

1. reads the ID3v2 tag (`read_id3v2_tag_bytes`, at most `MAX_REHEARSED_TAG_BYTES`, 64 MiB);
2. applies `_discard_unserializable_legacy_frames`, `_replace_managed_frames`, the output
   version and the MusicBrainz join, and keeps unparsed frames (`keep_unparsed_frames`);
3. saves into a `BytesIO` and parses it again (`_tags_from_bytes`, `load_v1=False`);
4. runs the involved-people, exact-credit and preservation checks on
   `tag_preservation.capture_id3_tag_bytes` snapshots (no ID3v1 items on either side; when an
   ID3v1 comment is to be written, it checks that the trailer exists).

Non-ID3 formats get no verdict. The setting is `rehearse_tag_writes` (Settings > Backups and recovery).

</details>

<details>
<summary><strong>Failure isolation</strong></summary>

`automation/isolated_writes.py` isolates a failing file in a batch of metadata writes:
`IsolatedMetadataWriter` (with a decision recorder, a candidate prefix, a move seam,
`failure_class=` and `plan_classes=`), `RoundFailed`, `WriteOutcome`, `failure_reason`,
`stop_document`, `exact_value_failure_class`, `no_move_scope` and `MAX_ISOLATION_ROUNDS` (3).

- When the single or bulk executor fails, the round raises `RoundFailed` (the failing `FilePlan`,
  whether recovery is required, the round's identities, the files left out as changed). The loop
  leaves the failing file out and retries, up to `MAX_ISOLATION_ROUNDS` rounds. Rounds after the
  first accept a file only with the first round's size and SHA-256 (`baseline`).
- `WriteOutcome` collects `failed_files` (each with its `detail`), `isolated_failures`,
  `not_written` and the stop reason. `failure_reason` names OS errors before staging errors.
- Failure classes: `exact_value_failure_class` maps an `ExactValueError` in the exception chain to
  `exact:<field>`. With `UserSettings.isolate_failure_class` (Settings > Backups and recovery),
  `_same_failure_class` removes the remaining plans of that class after `record_round`, and
  `WriteOutcome.exclude_same_class` reports them (`same_failure_class`, `failure_class`,
  `same_class_excluded_count`). Only the credits repair supplies classes
  (`credits_operations._plan_classes`: `exact:<change field>`).
- `write_isolating(reviewed_sources=...)` checks each supplied Preview identity against the
  freshly captured path, size, modification time and SHA-256 before recording a decision. A
  missing or different identity leaves that file out. Retries after rollback keep the exact
  path spelling and check the bytes captured in the first round.
- `write` captures identities through `batch_reads.ordered_reads` and leaves manifests out that
  break a path limit (`path_refused`, `WriteOutcome.exclude_path_refused`).
- Users: `ArtistNameOperations._write_isolating` (with `record_unify_decision` and
  `_artist_unify_move_scope`; `_failed_result` journals `FAILED` and returns the structured
  failure), the release-ID repair (`record_release_ids_decision`, `no_move_scope`), the credits
  and comment-frame repairs, and the duplicate-copies carry.

`BulkMetadataMutationError` carries `operation_id`, `failed_member_index`,
`failed_member_operation_id`, `completed_members`, `compensated` (tri-state) and `detail`.

**A stopped batch that keeps its files (0.8.65).** `BulkMetadataMutationExecutor.apply(...,
when_stopped="keep_written")` no longer compensates when one member cannot be finished:

- The error's `stopped` (`StoppedBatch`) holds the receipts that stay written (`kept`), the member
  set aside (`set_aside`: `SetAsideMember` with `state` `unchanged`, `written` or
  `needs_recovery`, and its reason) and the positions never started. `compensated` is `False`.
- A member whose Apply raised although `file_recovery.roll_forward_file_apply` proves its write
  is treated as written, and the batch goes on.
- The batch falls back to compensation when a written member has no Undo of its own
  (`_has_its_own_undo`: a shared playlist update, a grouped lyrics or tag-edit decision) or
  `lyrics_companions` were given. The default, `put_back`, is the contract every other caller
  keeps.
- The journal's last event is `RECOVERY_REQUIRED` with a `stopped` document. It also carries the
  `settled_partial` resolution at once when every member is settled
  (`application/batch_settlement.settle_members`: written, put back, not started). Otherwise
  start-up recovery (`bulk_file_recovery._settle_stopped_batches`) and Reconcile inventory
  (`batch_settlement.settle_stopped_batch`) close it once the member's own record is settled.
- A compensation or a Bulk Undo that cannot put a member back records `put_back_failure` (the
  member, its Undo's operation id, the reason) and says so in its message.

**A stopped batch whose playlist was never updated (0.9.9).** The last member of a batch rewrites
the playlists for all of its songs. A batch that stopped before that has songs at their new places
and lines that name the old ones:

- `batch_settlement.judge_stopped_batch` reads the journals only. It gives either the settlement or
  the `UnwrittenPlaylists`: the playlist edits no member made, for the songs that stay written.
- `UnwrittenPlaylists.lines` reads the playlists: `OLD` (every line names an old place), `RIGHT`
  (none does), `MIXED` or `UNREAD`. A playlist that is gone names nothing.
- Startup (`bulk_file_recovery._put_back_unwritten`) puts the songs back, newest first, only when
  the lines are `OLD` and `check_undo_preview` accepts every song first. It is all or nothing, and
  each song has its own `file_undo` journal, so a start that ends part-way is finished by the next.
- With Plex or Navidrome connected (`servers_with_history`, from the settings only), startup moves
  nothing. The server may have read the new names since. Only `AutomationService.undo_review_apply`
  records the songs' plays, ratings and playlist places before they move, and that needs the
  server's answer. `UnwrittenPlaylists.detail` then asks for the Undo. Plex counts while Playlist
  carry or the rating and play carry is on; Navidrome counts for songs in a mapped folder.
- `settle_stopped_batch` closes the batch only when the lines are `RIGHT`. Until then it stays in
  the recovery list, without the inventory choice, and `stopped_batch_undo` offers its Undo.
- That Undo is refused while a line names a new place, because the playlist would then name a
  missing file.

**Interrupted Bulk Undo.** The startup file and projection passes leave an open batch's
prepared and published restores to `bulk_file_recovery` and `bulk_undo_recovery`.
The intent still binds the same members. An intent alone can settle in the file pass.

- Before publication, verify the stage against the original backup before checking who owns
  the album art. At promotion intent, keep a verified copy and receipt in `interrupted-stage`.
  Without a stage, its receipt or the original, recovery cannot distinguish a later move
  from a cleanup. It leaves the entry open.
- After publication, keep the restored song. Check the applied bytes and record source
  removal intent before finishing the playlist and companion moves. Hold the original open
  while retiring the verified applied file. Windows denies changes through that handle.
  If the person has removed that second copy, verify the original and finish any
  pending sidecar moves. A drive or folder error cannot prove absence. An interrupted
  rollback follows its own durable intent before another attempt.
- Both exact playlist stages must survive to fill the gap between retirement and
  publication. An interrupted companion move needs its verified backup, ownership
  and matching bytes. Once committed, those files can be edited independently.
- Before projection, verify the original. A later path is read-only evidence when path
  history resolves to the approved inventory record and size and SHA-256 match. A missing
  or different song stays in Activity while independent restores continue.
- Projection records `PROJECTION_UPDATED` in the same transaction as the Library update.
  After that, the file needs only its final journal entry. To close the group,
  `restored_members` checks each committed Undo against its Apply parent. Later edits,
  moves and deletions belong to the listener. An older batch already marked
  `RECOVERY_REQUIRED` authorizes no new file work.

**Undo grouped Review writes.** Activity hashes the ordered operation IDs of separate Review
writes folded into one row. The batch planner reconstructs the row from the journals before
preview and execution. The confirmation binds both its identity and the subset offered.
The preview checks the files newest first, using the exact bytes a newer offered Undo
will restore when two writes affect the same song or playlist. Saved covers are checked
against their own artwork journal. The runner checks each actual file again before its
ordinary Undo, which puts back a saved cover before undoing the tags.

The run result keeps the ordered list of Apply IDs in `group_members`. Continue checks
that list against the journals and the original confirmation. While rebuilding the row,
the runner can look past its own file Undos within the bounded Activity read. A direct
call without a previous run result can look past the newest consecutive file Undos only
when every one belongs to the original ordered group. Only a real Bulk Apply has a batch
settlement.

**Undo everything a stopped batch wrote (0.8.65).** `application/stopped_batch_undo` puts back
every member of a stopped batch that is still written, newest first, each through the caller's
per-file Undo (`AutomationService.undo_review_apply`, which also carries Plex playlist entries and
projects the Library):

- `plan_batch_undo` reads each member's journal and its `undo_heads`: written and not undone is
  put back; a committed Undo counts as put back; an unfinished Apply or Undo is left out until
  recovery. With `check_files` it runs `MetadataMutationExecutor.require_undo_layout` on each, so
  a file changed since is named before anything is done.
- The confirmation (0.8.65 review) is a digest of the batch and the members the preview
  offered, followed by their places in the batch as a 256-bit mask (`_confirmation`,
  `_confirmed_indexes`): the run puts back only those, so a member listed as left out, or as
  changed, is never put back under it (`not_offered`). A second run, or Continue after a Cancel,
  uses the same one and skips what is back.
- One run at a time: `batch_undo_runs.claim` registers the run in this process and refuses a
  second one (`ALREADY_RUNNING`); the `running` mark records the process (`process_fields`).
  Acting on a mark (a new run, start-up, Reconcile inventory) counts only this process's runs as
  live (`live_here`), since only the writer runs one; showing it (the recovery list, Activity)
  also counts another process that still exists (`may_be_live`).
- `undo_stopped_batch` checks each file the same way first (`refused`, nothing recorded, with
  `kind` `changed`, or `no_backup` when the backup was released: its folder answers and the file
  is gone), then calls the per-file Undo (with its repairs when asked); an exception after the
  Undo recorded its intent is `failed`, and a file whose Undo has committed meanwhile is counted
  as put back, never changed or failed. It appends `batch_undo` to the batch's journal: `running`
  without the resolution (the batch is open again), then `finished`, `cancelled` or
  `interrupted` with the counts, the `message` and the settlement counted again. Nothing to put
  back appends nothing.
- `batch_settlement.judge_stopped_batch` leaves a batch Undo running in this process alone, and
  closes a `running` mark no run holds, marking it `interrupted`: at start-up
  (`_settle_stopped_batches`, `close_interrupted_run`) and through Reconcile inventory.
  `recovery_attention` leaves a batch being undone out of the recovery list and names an
  interrupted one ("Undo interrupted").
- `row_state` gives Activity's row why the action is not offered (no file reading: the journals
  and one look at each backup) and the last run's sentence and notes.
- A rollback never replaces another file at the old name (0.8.65 review): when a file other than
  the original is there (`removal_settling.name_state` is `present`), `_rollback_apply` leaves it,
  keeps the original in its backup and records `RECOVERY_REQUIRED` with the reason
  (`OLD_NAME_TAKEN`).

**Shares that answer late (0.8.65).** `application/removal_settling.settle_removal` looks again
for about five seconds after an accepted delete (`gone`, `delete_pending`, `present`); Apply
records a pending delete as `source_removal: delete_pending`. The rollback checks compare path,
size and SHA-256 (`_holds`), never the modification time. `_durable_copy`, the copy helpers,
Undo's promotion and the rollback renames retry a brief `PermissionError`
(`_retry_access_denied`). An Undo's recovery events carry `failure` with its step.

- On Windows the last look (`_probe`) opens only the file's attributes, sharing everything
  (`_open_attributes`: `CreateFileW` with `FILE_READ_ATTRIBUTES` and backup semantics). A file
  another program holds without sharing opens (`present`); a pending delete is refused with 5
  or 303 (`delete_pending`); 2 or 3 is `gone`. `os.open` cannot tell a held file from a pending
  delete there: the C runtime raises the same `PermissionError` (errno 13, no `winerror`) for
  both. POSIX keeps the open.
- Undo's replace in place (`_replace_restored_path_with_retry`) waits, then reads the file and
  its staged original again, then replaces, also before its last replace: the program that held
  the file may have saved it during the wait.
- **Downgrade.** A build older than 0.8.65 checks a write's payload fields when it appends to
  its journal and does not know `source_removal`. After a write that carries it, such a build
  refuses to append to that write: it can neither finish the write's Library update nor recover
  it, and the update stays pending until 0.8.65 or later runs again. Reading, History and Undo
  are not affected (Undo builds a payload of its own), nor are the new batch fields.

Tests: `tests/unit/automation/test_v0748_artist_unify_isolation.py`,
`tests/unit/application/test_bulk_metadata_mutation.py`,
`tests/unit/application/test_v0865_apply_safety.py`,
`tests/unit/application/test_v0865_stopped_batch.py`,
`tests/ui/test_v0748_artist_unify_isolation_dialog.py`.

</details>

<details>
<summary><strong>Credit values</strong></summary>

`audio/credit_values.py` holds the credit rules every writer follows:

- `credit_unchanged`: a set composer/producer/publisher equal to what the reader reads leaves the
  field untouched;
- `credit_entries`: the inverse of the readers' "; " join of distinct names;
- `replace_role_entries` / `other_role_entries`: an involved-people list with only one role's
  entries replaced or removed.

In ID3, `_replace_managed_frames` reads involved people through `_read_view_involved_people` (TIPL
when present, else IPLS: the reader's view) and replaces one role with `_replace_involved_role`;
`_reader_value_unchanged` keeps a multi-valued TCOM/TPUB the reader already reads as the set
value; `_verify_involved_people` compares `_StoredInvolvedPeople` (untranslated TIPL, IPLS and TMCL
pairs) of the source and the staged copy. `id3_reader.involved_people_text` and `frame_text` are
the reader's own values; `mp4_reader.metadata_from_mp4_tags` is the MP4 reader's. The Vorbis
(`vorbis_comments.apply_managed_values`; `_replace` takes a tuple), MP4 (`_set_freeform` takes the
entries), APE and ASF writers first compare with their reader's value of the loaded tags.

Tests: `tests/unit/audio/test_v0751_credit_roles.py` (every format),
`tests/integration/test_v0751_credit_roles_apply.py`.

</details>

<details>
<summary><strong>Loading and saving an ID3 rewrite</strong></summary>

`id3_writer._load_tags_for_rewrite` loads the tag exactly as the file stores its frames
(`translate=False`, `load_v1=False`). Mutagen's v2.4 translation (`update_to_v24`) would change
frames the write does not manage (TYER/TDAT/TIME into TDRC, TORY into TDOR, IPLS into TIPL, an
IPLS beside TIPL dropped, RVAD, TRDA, TSIZ and unknown EQUA deleted), and loading the ID3v1 trailer
would merge its fields into the tag as frames that the save then stores for real. The managed
frames are replaced (the date: every TDRC, TYER, TDAT and TIME frame, then TDRC). `_capture_id3`
also loads with `load_v1=False`.

`_save_rewritten_tags` saves with `v23_sep=None` (after `_join_managed_musicbrainz_values` keeps
MusicBrainz ids "/"-joined), applies `store_values_exactly` before an ID3v2.3 save, and
`_restore_id3v1_comment` writes the trailer comment back after the save rebuilds the trailer.

`_replace_front_cover` keeps non-front pictures; so do
`vorbis_comments.remove_front_cover_comments`, the FLAC block list, `ape_media._front_cover_items`
and the ASF `WM/Picture` list.

</details>

<details>
<summary><strong>Tag preservation</strong></summary>

`audio/tag_preservation.py` is the one module every writer calls to prove that a write changed
only what it manages.

- `capture(path, suffix)` reads a `TagSnapshot` of `TagItem(key, value, field)` items:
  - ID3: a frame by Mutagen `HashKey` (untranslated), one item per involved-people pair,
    `ID3:APIC` for every picture in order, unknown frames, the ID3v1 comment;
  - Vorbis: a comment by its exact key; FLAC blocks as `FLAC:PICTURE` / `APPLICATION` /
    `SEEKTABLE` / `CUESHEET`, an ID3 tag in front as `FLAC:ID3v2`;
  - MP4: atom values, `_failed_atoms` and the `udta`/`meta` atoms;
  - APEv2 items; ASF attributes with type, language and stream;
  - `unreadable`: ID3v2.3/2.4 frame IDs a raw walk finds that Mutagen did not parse.
- `field` is the logical field a write may manage (`title` ... `genre`, `composer`, `producer`,
  `publisher`, `involved_people`, `cover`, `musicbrainz:<field>`) or `None`.
- `metadata_scope(values, current, artwork=)` and `cover_scope()` build the `WriteScope`
  (`WriteScope.removals` lists items a write may remove).
- `PreservationCheck.start(...)` / `.finish(staged, label)` wrap `compare` / `require_preserved`,
  which raise `TagPreservationError` (an `ID3WriteError`, so every transaction boundary handles
  it). `.document()` and `preservation_error_document(exc)` give the structured reason the API
  puts in `detail.preservation`.
- Callers: `id3_writer.stage_id3_copy` and `replace_artwork_in_staged_copy`, the
  `stage_*_metadata_copy` and `replace_*_artwork_in_staged_copy` functions of `flac_media`,
  `ogg_media`, `mp4_writer`, `ape_media` and `asf_media`, and
  `truncated_frame_repair._require_tags_unchanged`.

A new writer must call it; a new normalization belongs in the module docstring, `data-safety.md`
and `tests/unit/audio/test_v0753_tag_preservation.py`.

</details>

<details>
<summary><strong>Exact involved people and exact credits</strong></summary>

`ManagedID3Values.involved_people: InvolvedPeople` (the exact TIPL/IPLS list) and
`exact_credits: ExactCredits` (exact composer/producer/publisher values for every writer, plus the
ID3 `id3_frames` that undo "/" joins) are optional manifest keys (`mutation_plan`), verified by
`_verify_involved_people`, `_verify_stored_involved_people` and
`tag_preservation.require_exact_credits` (`credit_view`).

</details>

<details>
<summary><strong>Exact frames</strong></summary>

`id3_writer.exact_frame_refusal(key, values)` is the one rule that the credits planner
(`credits_audit.joined_frames` / `joined_frame_refusals`, `_classified_joined_frames`) and the
writer (`_write_exact_frame`) both apply: the values fit `exact_frame_allowed`'s limits and, for
ID3v2.3 and v2.4, some encoding round-trips them (`exact_frame_round_trips` saves the frame alone
into an in-memory tag and parses it; `exact_frame_encoding` keeps the frame's encoding, else
UTF-16, for v2.4 also UTF-8). Value limits: `_MAX_EXACT_VALUE_LENGTH` (32,768) and
`_MAX_EXACT_FRAME_CHARACTERS` (65,536).

Mutagen's v2.3 reader drops trailing NUL-only data (an empty last Latin-1 value), so
`store_values_exactly(tags, version)` applies the same fix to every frame before every ID3v2.3 save
(`_save_rewritten_tags` and the rehearsal), using `_frame_reads_back` and
`tag_preservation.id3_frame_value`.

`ExactValueError(ID3WriteError)` carries `field` and `reason` (`joined_frame_not_writable`,
`joined_frame_not_representable`, `frame_missing`, `exact_verification_failed`);
`tag_preservation.require_exact_credits_in` / `exact_credits_mismatch` raise and name it;
`_verify_stored_involved_people` raises it for the exact involved-people list.

Tests: `tests/unit/audio/test_v0755_exact_frames.py`.

</details>

<details>
<summary><strong>Genres and ID3v1 comments</strong></summary>

- Genres: `genre_values_refusal`, `plain_genre_values` and `EXACT_GENRE_KEY` (`TCON`) write TCON
  through the exact-frame path; `ManagedID3Values` requires the managed genre to be the first
  restored genre; `_reader_genre_unchanged` keeps several genres on a write.
- ID3v1 comments: `ExactCredits.id3v1_comment`, `id3v1_comment_refusal`, `_v1_comment_to_write`,
  `_without_id3v1_comment`.
- Settings `credits_restore_genres` and `credits_restore_id3v1_comment`
  (`ui/write_safety_settings.WriteSafetySettingsGroup`). The credits-audit side is in [Library
  audits](library-audits.md)
  "Credits audit and repair".
- Tests: `tests/unit/audio/test_v0756_genres.py`, `tests/unit/audio/test_v0756_id3v1_comment.py`,
  `tests/ui/test_v0756_credits_restore_settings.py`.

</details>

<details>
<summary><strong>Copied comment frames</strong></summary>

When Mutagen merges an ID3v1 trailer comment into a loaded tag, a save that stores it creates the
ID3v2 frame `COMM:ID3v1 Comment:eng` (`COPIED_V1_COMMENT_KEY`) in a file whose ID3v2 tag had no
plain comment. The writer can remove such a copy:

- `merged_v1_comment` (Mutagen's reading of a trailer comment), `copied_v1_comment_refusal`;
- `ManagedID3Values.remove_copied_v1_comment` (the manifest key is present only when set),
  `_remove_copied_v1_comment`, `_verify_copied_v1_comment_removed`;
- `tag_preservation.WriteScope.removals`, `copied_v1_comment_item`.

The audit and repair are in "Comment-frames audit and repair" under [Library
audits](library-audits.md). Tests:
`tests/unit/audio/test_v0757_copied_comment_frame.py`.

</details>

<details>
<summary><strong>Unparsed ID3 frames</strong></summary>

`tag_preservation.unparsed_id3_frames`, `unreadable_item` and `_raw_id3_frames_in` find ID3v2.3 and
v2.4 frames Mutagen did not parse. `id3_writer.keep_unparsed_frames` keeps them in
`stage_id3_copy`, `rehearse_id3_write` and `replace_artwork_in_staged_copy`; the summary names the
frame (`_id3_frame_name`). Tests: `tests/unit/audio/test_v0760_unparsed_frames.py`.

</details>

<details>
<summary><strong>MusicBrainz release identity</strong></summary>

`domain/release_identity.py` holds the pure rules: `FIELDS`, `RELEASE_SCOPED`, `EDITION_FIELDS`,
`normalize_values`, `MusicBrainzIdentifiers` (what a file carries), `MusicBrainzTags` (what a write
manages: per field `None` keeps it, the exact values set it, `()` removes it), `ReleaseContext`
(the approved candidate's MusicBrainz release as its evidence names it) and
`plan_release_identity(current, context=, album_from_context=, album_changed=, artist_changed=,
album_artist_changed=, written_artist_matches_context=, written_album_artist=)`, which returns a
`ReleaseIdentityPlan` (rule `release_context`, `same_release`, `album_changed` or
`album_unchanged`; `tags` only for fields that change).

`audio/release_identity.py` reads (`read_musicbrainz_identifiers`,
`musicbrainz_identifiers_from_tags`; `read_release_identifiers` derives from them) and writes
(`apply_id3_musicbrainz`, `apply_vorbis_musicbrainz`, `apply_mp4_musicbrainz`,
`apply_ape_musicbrainz`, `apply_asf_musicbrainz`) symmetrically through one name table
(`FIELD_NAMES`): every alias a reader maps to a field is removed before the canonical key
(`TAG_SYSTEM_KEYS`) is set.

`ManagedID3Values.musicbrainz` carries the plan into every writer
(`id3_writer._replace_managed_frames`, `vorbis_comments.apply_managed_values`, the MP4, APE and
ASF writers) and into the staged-copy verification (`_verify_managed_values`,
`tag_support.require_musicbrainz_values`, `mp4_writer._verify_payload_and_metadata`).
`mutation_plan.managed_values_document` writes `managed_values.musicbrainz` only when it is set, so
manifests without it keep their documents and ids.

`application/release_identity.py` reads a candidate's context (`candidate_release_context`: the
candidate's MusicBrainz UUIDs, the `recording` payload of its run, else the newest of that
recording) and plans a write (`plan_write_release_identity`). Callers:
`AutomationService._build_file_manifest` (Apply, Bulk Apply, Full Auto and its single rewrite; the
result rides on `CollisionSafeMutationManifest.release_identity`) and
`ReviewApplyController._build_file_manifest`.

Tests: `tests/unit/domain/test_v0750_release_identity_rules.py`,
`tests/unit/audio/test_v0750_release_identity_write.py` (every format, read/write symmetry),
`tests/unit/audio/test_v0744_release_identity.py`.

</details>

<details>
<summary><strong>Artist spelling convergence</strong></summary>

Writes converge on the artist-name authority (`ArtistNameAuthorityStore.canonical_for_key`)
through `AutomationService._converged_artist_spelling` (in `approve()` and for the album artist of
`_build_file_manifest`) and `_artist_identity_has_canonical` (Full Auto's artist gate).
`standardized_target_relative` (service module) renders a write's target path for both Apply and
unification. Tests: `tests/unit/automation/test_v0746_artist_name_convergence.py`.

</details>

<details>
<summary><strong>Journaled tag before-state</strong></summary>

`metadata_mutation.MetadataMutationExecutor` records `tag_before_state` (`before_state_document`,
`TAG_BEFORE_STATE_KEY`, accepted by `validate_file_transaction_payload`) on the PREPARED event
only, unless `journal_tag_before_state` is off (read by `FileTransactionEventStore.load_settings`).
`_tag_before_state` returns `(snapshot, document)`; the snapshot goes to
`stage_id3_copy(..., source_snapshot=)`, so the source tags are captured once. Tests:
`tests/integration/test_v0753_journal_before_state.py`.

</details>

<details>
<summary><strong>Fewer round trips on a network share</strong></summary>

`metadata_mutation._assert_no_reparse_components` asks one `lstat` per path component (`_absent`
mirrors the errors `Path.exists()` treats as absent), and the before-state snapshot is reused for
staging (above). Tests: `tests/unit/application/test_v0757_write_round_trips.py`.

</details>

<details>
<summary><strong>Parallel planning reads</strong></summary>

`application/batch_reads.ordered_reads` reads with `PLAN_READ_WORKERS` (8) lanes: ordered, bounded
read-ahead (2 x lanes); the first failing item in order raises; a closed generator cancels the
rest. Users: `IsolatedMetadataWriter.write` (identity capture), the plans of `ReleaseIdOperations`,
`CreditsOperations`, `CommentFrameOperations` and `ArtistNameOperations` (which stops exactly where
the serial loop stopped), and the duplicate-copies `run_audit`. Tests:
`tests/unit/application/test_v0757_batch_reads.py`.

</details>

<details>
<summary><strong>Bounded derived names</strong></summary>

Every name the write path derives from a file name stays within `domain/path_limits`:

- `mutation_plan.staging_name` (identity flag `staging_name: bounded-v1` in
  `_calculate_manifest_id(bounded_staging_name=)`, `_staging_name_rule` in `__post_init__`),
  `undo_staging_path(s)` and `rollback_copy_path(s)` (in `mutation_plan`, re-exported by
  `file_recovery`);
- `artwork_transaction_repository.artwork_undo_staging_path(s)`;
- `metadata_mutation._durable_copy`, `_rollback_undo`;
- `artwork_mutation` (stage, Undo, `_restore_backup` without `tempfile`);
- `filename_rename` (rename stage, numbered backups);
- `domain/lossless_conversion.staging_path`, `encode_path`;
- the restore copies of `lossless_conversion`, `duplicate_recycle` and `folder_art`;
- the `library_export` and `settings_profile` temporaries.

Recovery finds both the bounded and the unbounded spelling (`operation_name_candidates`). Tests:
`tests/unit/application/test_v0760_bounded_staging.py` (a share's name limit simulated),
`tests/unit/application/test_v0760_derived_names_recovery.py`.

</details>

<details>
<summary><strong>Path readiness</strong></summary>

`application/path_readiness.py`: `PlannedPath`, `planned_write_paths`, `write_path_violations`,
`manifest_path_violations`, `planned_path_violations`, `settings_max_path`,
`settings_backup_root`, `path_violation_message` and `filename_limits`. Write readiness turns
violations into `not_writable_path` refusals (above).

- Planners: `artist_name_operations._plan_file`, `release_id_operations`, `credits_operations`,
  `comment_frame_operations`; `service._predicted_write_refusal` and
  `_full_auto_planned_write_refusal`; the desktop Apply preflight.
- Executors: `metadata_mutation._require_paths_within_limits` (`PathLimitError`) and
  `BulkMetadataMutationExecutor._require_paths_within_limits` (`refused_member_indexes`).
- Tests: `tests/unit/application/test_v0760_failure_detail_and_readiness.py`,
  `tests/unit/automation/test_v0760_path_readiness_writes.py`.

</details>

<details>
<summary><strong>Failure detail</strong></summary>

`application/failure_detail.py` (`failure_detail`, `detail_of`, `describe`, `os_error_text`,
`validate_failure_document`, `FAILURE_KEY`) is the structured description of a failed write:

- `MetadataMutationError.detail`, the Apply's `step` tracking and `_apply_error`;
- the file journal's `failure` key (validated in `validate_file_transaction_payload`, stripped by
  `file_recovery._RECOVERY_PAYLOAD_KEYS`);
- the bulk journal's `error_detail` / `failed_member_index`; `BulkMetadataMutationError.detail`;
- `isolated_writes.failure_reason` (OS errors before staging errors), `failed_files[].detail`;
- `api.media_write_error_detail` (`failure`, `refused_member_indexes`).

Cleanups after a failure: `id3_writer.discard_partial_copy`, `file_system_error`,
`staging_os_error` (every backend).

</details>

<details>
<summary><strong>Recovery of interrupted Applies</strong></summary>

`application/interrupted_stage.py` (`InterruptedStageDisposal`,
`set_aside_interrupted_stage(..., kind=)`, `recorded_disposal`, `INTERRUPTED_STAGE_FOLDER`
`"interrupted-stage"`, `RECEIPT_NAME` `"receipt.json"`) moves an operation's own incomplete staged
copy (or partial backup) into `<backup root>/interrupted-stage/<operation id>/` with a receipt and
removes it through the remover the caller passes (`file_recovery` passes its module-level
`remove_verified_file_by_handle`).

Windows applies the deletion to the verified handle. On Linux and macOS,
`application/recovery_retirement.py` keeps the file and both directories open. It moves the
name into a new private folder on the same volume, then checks the inode and the caller's
evidence again before unlinking inside that folder. File operations use directory descriptors
so reusing a directory name cannot redirect them. A competing file at the old name stays there.

To return a disputed file, recovery tries a no-replace move, a hard link and finally an
exclusive copy verified through both open files. If the return fails, recovery reports the
held file and leaves it in the private folder. A failed copy can also leave a short file at
the shared name. Check both files before removing either. Recovery requires a volume that
can provide private directories and stable file identities.

`application/file_recovery.py`:

- `_assess_intent` gathers read-only evidence (`_IntentAssessment`, with `artifact_kind`): the
  Apply's staged copy, a partial Apply backup, and an Undo's staged or partial safety copy
  (`_inspect_copy`, `_undo_stage_reason`, `_undo_safety_path`). An Undo stage has to match
  the beginning or all of the verified backup. The identity and digest of the inspected copy
  follow it to `set_aside_interrupted_stage`, which checks both before removing it.
- `_intent_stage_reason` gives `not_larger_than_source` or `not_a_verified_result` (through
  `_staged_copy_verifies`), and `finished_but_not_recorded` for a complete copy of an Apply that
  changes playlist lines.
- An Apply that changes playlist lines, and the Undo of one song, can leave playlist copies its
  journal doesn't name. `unrecorded_playlist_stages` proves them read-only, and
  `discard_unrecorded_stages` removes them, each read again. A later try of the same plan reuses
  its exact playlist backups (`kept_playlist_backups`).
- With recorded copies, `playlist_was_never_published` lets a song go back from `PREPARED`,
  `PROMOTION_INTENT` and `TARGET_PROMOTED` whatever a person did to the playlist since. Later
  events still need one of the two exact sides (`settle_review_playlist_swaps`).
- `_classify_intent` returns `(outcome, disposal)`; `_classify_with_stage` is what
  `recover_file_transactions` and `retry_required_file_transaction` call.
- `intent_stage_not_promoted` (`IntentStageEvidence`) and `recheck_intent_stage_apply`
  (`IntentRecheck`) re-evaluate a recovery-required intent-only Apply; `_intent_checkpoint` and the
  startup recheck include `file_undo`.

`application/superseded_apply.py` holds `find_superseding_write` (read-only, `SupersedingWrite`)
and `supersede_never_promoted_apply`; it walks committed byte events through
`FileTransactionEventStore.committed_writes_from` (the same byte-event walk as
`WrittenTwinRepository.events_from`) and compares paths through `filesystem/path_identity`.

`recover_file_transactions` runs roll-forward, then the recheck, then the supersession over
`list_attention()`; `FileRecoverySummary` reports `rechecked_not_promoted`,
`interrupted_stages_set_aside` and `superseded` (`TransactionRecoverySummary.file_*`, printed by
`cli._start_writer_lease`).

Tests: `tests/integration/test_v0751_interrupted_apply_recovery.py` (the recovery matrix and an
end-to-end sequence with a real cover write),
`tests/unit/automation/test_v099_apply_crashes.py` (every cut point of an Apply with playlist lines,
for Artist names, an album and one song),
`tests/unit/automation/test_v0751_interrupted_apply_interfaces.py` (HTTP, MCP, CLI and server
startup on a synthetic FLAC sandbox), `tests/unit/db/test_v0751_recovery_payload_fields.py`.

</details>

<details>
<summary><strong>Recovery of interrupted cover writes and cover Undo</strong></summary>

`application/artwork_recovery.py` mirrors the file rules:

- `_intent_outcome(event, parent)` classifies an intent and sets aside the operation's own staged
  copy or partial backup through `set_aside_interrupted_stage(..., kind=)`; the set-aside root of
  an Undo is `backup.parent.parent.parent`.
- `cover_intent_not_promoted`, `recheck_intent_stage_artwork_apply`.
- `find_superseding_cover_write` / `supersede_never_promoted_cover_apply`, using
  `ArtworkTransactionEventStore.committed_writes_from` and `first_event_time`.
- Cover Undo: `_assess_cover_undo_intent`, `_undo_parent_backup` (the parent's committed Apply
  through `committed_apply`), `_is_partial_copy(..., strict=False)`; only in the first
  classification (`recover_artwork_transactions` pass 1).
- Summary fields `rechecked_not_promoted`, `interrupted_stages_set_aside`, `superseded`
  (`TransactionRecoverySummary.artwork_*`, printed by the CLI).

The cover-recovery transitions come from `0057_artwork_recovery_roll_forward`. Tests:
`tests/integration/test_v0755_interrupted_cover_and_undo_recovery.py`,
`tests/integration/test_v0756_interrupted_cover_undo.py`.

</details>

<details>
<summary><strong>Recovery attention and reconciliation</strong></summary>

`RecoveryAttentionService.inspect` marks rechecked and superseded heads
(`_from_file(not_promoted=, superseding=)`, `RecoveryAttention.interrupted_stage_path`,
`.superseded_by_operation_id`) and `reconcile_inventory` applies them (`_rechecked_item`,
`_superseded_item`; for covers and Undo `_rechecked_cover_item`, `_superseded_cover_item`;
`RecoveryReconciliationItem.resolution`, `RecoveryReconciliationResult.resolutions`). The payload
keys are in "Recovery payload keys" under [Database, migrations and
retention](database.md).

</details>

<details>
<summary><strong>Filename rename refusals</strong></summary>

- `FilenameRenameError.code` (`application/filename_rename.py`) names the refusal:
  `filename_rename_refused`, `filename_rename_rolled_back` or `filename_rename_recovery_required`.
  `api.py`'s `FilenameRenameError` handler answers 409 with that `detail`; over MCP see [Automation
  service and transports](automation-service.md)
  "Typed refusals".

</details>

<details>
<summary><strong>Recovery capacity and usage measurement</strong></summary>

- After a refused copy, `application/write_space.py` checks the error chain for a full drive,
  reads free space again and reports a drive letter or the folder's role. The minimum comes from
  the source, previewed payload or SQLite page count. An encoder's output size can be unknown.
  Only use this refusal before publication or after the journal confirms an aborted write.
  Sizes use the scale of `domain/byte_sizes.py`, as the window's do.
- A full drive can leave an empty file at a new copy's name. `plex_nfo_transactions._exclusive_copy`
  removes it only on a drive where a file number proves which file it is: local NTFS and the Linux
  drives in `file_identity.LINUX_FILE_SYSTEMS`. On FAT, a share, an overlay or a Windows folder in a
  container the file stays, and `UnfinishedCopy` names it in the message. A file that already holds
  something stays and is named on every drive.
- `application/recovery_capacity.py`: `measure_recovery_usage` (one cancellable walk of the
  recovery folder plus the disk), `evaluate_recovery_capacity` (no I/O), `recovery_disk_space`,
  `recovery_root_key`.
- `application/recovery_usage.py`: `recovery_journal_mark` (the highest row id of each
  recovery-writing journal, taken before the walk) and `measurement_is_current` (same folder, same
  mark, at most 600 s old).
- Desktop: any measurement is shown. A duplicate removal's preview checks as the server does
  (`service._recovery_capacity`, off the window's thread). Every Review Apply checks in its preflight
  worker, before its confirmation (`BackupControls.assess_recovery_capacity`; since 0.8.62 it
  answers from this process's figures within the headroom, or waits for a count), and since
  0.8.63 its write's worker checks again before it changes anything (below).
- Server: a walk is reused for `usage_cache_seconds`, and the reuse reserves what it allowed
  (`_CachedUsage.reservations`, ordered by `_RESERVATION_ORDER`, carried across a walk that ran
  meanwhile). A reused walk allows an action only if walk + reservations + action fit; otherwise it
  walks again, and always walks again before a refusal. The reported figures stay the walk's
  (`_MeasuredUsage`).
- Tests: `tests/unit/application/test_v0774_recovery_usage.py`.
- 0.8.63, one fast count per process:
  - `walk_here` lists the folders below the root on `RECOVERY_WALK_THREADS` (8) daemon lanes
    (`_count_folder`, `_walk_on_lanes`): exact totals, the same refusals, one safety bound for
    all lanes (`_EntryBudget`), progress on the caller's thread after each folder.
  - Every walk keeps the journals' mark read before it began (`_CachedUsage.journal_mark`;
    `journal_mark=` on the checks, the warm-up and the background walk).
    `measure_recovery_usage(journal_mark=)` stands on the walk it waited for, or on a finished
    walk that is still current (`_adopted_measurement`), instead of walking again.
  - A background walk takes its owner's `cancelled`; a check waiting for a walk its owner
    stopped starts its own (`_awaited_background_walk`).
  - The desktop counts `START_DELAY_MS` after start-up (`BackupControls.start_recovery_count`)
    and stops on close or a deploy (`application/recovery_count.RecoveryCountStop`).
  - The API server counts `START_DELAY_SECONDS` after it starts
    (`automation/recovery_count_start.ServerRecoveryCount`, from `cli._start_recovery_count`),
    its walk in a child process (`in_child_process=`), stopped by a drain, a deploy or the
    shutdown; `system.activity` shows `start_up_count` and each walk's `counted_so_far`.
  - The confirmed write checks again before it changes anything
    (`ui/recovery_recheck.recheck_before_write`): the preflight's reservation is given back
    (`on_reserved=`, `release_recovery_reservation`) and the desktop check runs again with
    `fresh_seconds=` (ten minutes from the count's start once a write was recorded since).
    Its wait for a count shows the count on the Apply's line, with Cancel
    (`RecoveryRecheckCancelled`: nothing written, the approval stays).
  - One owner per Apply for its reservation (`ui/recovery_recheck.ApplyReservation`, T1005
    finding 8): the checks hold it (`holder`), the write takes it (`handed_to_write`), and it
    is given back whenever no backup was kept (`give_back`: a declined confirmation, any other
    end of the checks, a write that could not start, a refused or cancelled re-check, a write
    that stopped before its first backup or released its backup) or kept while one stays
    (`keep`).
  - T1005: a walk a check needed that fails stands its last figures in only as stale ones
    (`_MeasuredUsage.fell_back`, finding 6); the mark also reads `audio_repair_events`,
    `plex_nfo_events` and `artist_image_events` (finding 7); the server's count leaves another
    caller's walk at once when stopped and its close waits at most `CLOSE_WAIT_SECONDS`
    (finding 11); each entry is charged to the safety bound as `_listed` reads it (finding 12).
  - T1006 finding 2, an Apply that converts MPEG Layer II first
    (`automation/convert_first_capacity.py`): its checks reserve the projected peak
    (`need`: the tag backups at the estimated converted size, the originals, the put-back
    copies), split into the parts of `application/recovery_reservation.ApplyReservation`
    (`TAG`, `CONVERSION`, `ROLLBACK`; `split_recovery_reservation`), so the conversion step
    reserves nothing more (`apply_repairs._run_step`). The rebuilt write is checked again with the
    real sizes (`reassess_after_conversion`; the service's `_reserve_conversion_peak` and
    `_reassess_converted`, the desktop's `_converted_reassessment`); a refusal puts the conversion
    back. `after_write_succeeded` and `after_write_failed` settle each part.
  - Tests: `tests/unit/application/test_v0863_recovery_count.py`,
    `tests/ui/test_v0863_recovery_count_ui.py`, `tests/ui/test_v0863_recovery_recheck_ui.py`,
    `tests/unit/automation/test_v0863_server_recovery_count.py`,
    `tests/ui/test_v0863_t1005_recovery_probes.py`,
    `tests/unit/automation/test_v0863_t1005_journal_mark.py`.
- 0.8.64, the other writes' rooms:
  - **Previews reserve nothing.** `assess_recovery_capacity(reserve=False)` (and
    `AutomationService._recovery_capacity(reserve=False)`) answers without `_reserve`. The
    service's previews pass it: the write's own check reserves when it runs. A test lists the 30
    writes whose check reserves on its own and fails on any other check that does not say.
  - **A removal's confirmed run owns its room** (`recovery_reservation.BatchReservation`). Library
    removal, one duplicate, Auto Deduplicate, duplicate copies, unreadable files and folder images
    are decorated with `owns_batch_reservation`:
    - their check, the run's own preview, reserves the room once (`holder`, through
      `AutomationService._batch_capacity`), before it compares the confirmation;
    - every copy left in recovery is counted (`kept`), and one whose removal failed after its copy
      was recorded too (`RemovalJournal.copy_recorded`);
    - when the run ends, however it ends (a confirmation that no longer matches, a cancel, an
      error), exactly that stays counted and the rest goes back (`close`).
    - **No copy is counted twice.** A removal inside a batch gets the batch's room (`_room`): it
      takes its share out (`lend`) and its own check reserves it there. Informative previews inside
      a batch don't check at all (`_check_capacity=False`).
  - **The desktop's own checks have one owner** too:
    - covers (`ArtworkApplyController`, `ApplyReservation`): the preflight's two checks hold the
      album's and the track's rooms (`_ALBUM_ROOM`, `_TRACK_ROOM`); the chosen scope keeps one, and
      every end without a write gives the room back (`_drop_preview_reservation`, also on
      `shutdown`). The write takes it (`_hand_reservation_to_write`); a committed write keeps it
      while its backups stay (full-file backups), and a failed one once it began writing
      (`writing`). A bundled cover's check in the write does the same.
    - renames (`FilenameRenameController`, `ApplyReservation`): the preview's check holds it;
      declined, nothing to rename, refused, failed or closed: given back. The rename takes it: a
      committed one keeps it (its backups stay for Undo), a failed one once it began them
      (`FilenameRenameService.execute(backing_up=)`), else it is given back.
    - The removal in Fingerprint look-alikes (`LookAlikesController`, `BatchReservation`):
      only the copies left in recovery stay counted.
  - A check that reserves after its owner ended (the window closed meanwhile) gives its room
    back at once.
  - Tests: `tests/unit/automation/test_v0864_preview_reservations.py`,
    `tests/unit/automation/test_v0864_batch_reservations.py`,
    `tests/ui/test_v0864_preview_reservations_ui.py`.

</details>

<details>
<summary><strong>Startup transaction recovery memo</strong></summary>

- `application/recovery_memo.RecoveryMemo` (fingerprint, `unchanged`, `remember`, `save`) is
  passed to `recover_artwork_transactions(memo=)` and `recover_file_transactions(memo=)` by
  `recover_media_transactions(memo_path=)` and by the desktop, so an unchanged state is not
  inspected again at the next start.
- The fingerprint covers every path the judgment reads. Some follow only from the plan: a
  playlist's backup and the copies prepared beside it (`file_recovery.recovery_paths`, 0.9.9).
  A test of a later start must pass `memo_path`, as the program does.

</details>

<details>
<summary><strong>The recovery-limit proposal</strong></summary>

- `application/recovery_limit.py` (pure): `propose_recovery_limit(current_bytes=,
  current_file_count=, disk_total_bytes=, disk_free_bytes=, minimum_free_percent=,
  share_percent=, volume=, volume_kind=)` -> `RecoveryLimitProposal` (`code` `proposed`,
  `no_headroom`, `volume_implausible`, ...; `proposed_bytes`, `proposed_file_count`,
  `reserve_bytes`, `headroom_bytes`, `volume_capacity_bytes`, `summary`, `explanation`).
- Integer arithmetic: reserve = ceil(total × percent / 100); growth = headroom × share // 100;
  `tidy_floor(value, above=usage)` rounds down to two significant figures of GiB, then whole GiB,
  MiB or bytes: the first step whose floor stays above the usage.
- `recovery_limit_warnings` (`above_proposal`, `beyond_volume` (strong), `proposal_unavailable`),
  `effective_recovery_limits` (sizing), `forecast_recovery_batches(needs, ...,
  policy=RecoveryLimitPolicy)` -> `RecoveryForecast`.
- `recovery_volume_label` (`os.path.splitdrive`: a drive such as `D:`, or a UNC share) and
  `recovery_volume_kind` (`GetDriveTypeW`; a UNC share is network).
- Settings `recovery_limit_sizing` (`manual` default, `follow_proposal`) and
  `recovery_limit_proposal_share_percent` (1-90, default 50); informationals in
  `ui/setting_details/safety.py`.

</details>

<details>
<summary><strong>Recovery capacity checks</strong></summary>

- `application/recovery_capacity.py`: `assess_recovery_capacity` /
  `evaluate_recovery_capacity(..., proposal_share_percent=None, limit_sizing="manual")`. With a
  share, `_assessment` proposes from the same figures, enforces the effective limits and builds
  the refusal (`_disk_space_refusal`, `_file_count_refusal`, `_proposal_hint`). The message
  starts "The recovery disk-space limit would be exceeded (X projected; Y allowed".
- `RecoveryCapacityAssessment` has `planned_*`, `maximum_*`, `limit_source` and `proposal`
  (defaulted, so positional construction still works); `RecoveryUsageMeasurement` has `volume`
  and `volume_kind`.
- `measure_recovery_limit(root, ...)` -> `RecoveryLimitReport` (`_report_usage`) reuses a
  capacity check's cached walk (with what was reserved since) and otherwise walks without
  caching, so a report never changes what a write's check reuses (`settings.update` must not
  seed the cache). A disk or walk error becomes an unavailable proposal.
- Service (`automation/service.py`): `_recovery_capacity` passes the share and the sizing;
  `_measure_recovery_limit`; `recovery_limit_report` (operation `settings.recovery_limit`;
  `changes` limited to `RECOVERY_LIMIT_FIELDS`); `_recovery_limit_warnings(before, after)` (only
  when a recovery field changed; used by `update_settings`, `preview_settings_import` and
  `apply_settings_import`); `_recovery_forecast(needs)` (one measurement, 600 s walk reuse). The
  auto-deduplicate's bound `recovery_policy` includes `limit_sizing` and
  `proposal_share_percent`.
- Write checks never reuse the desktop's displayed measurement on its own
  (`recovery_usage.measurement_is_current`). Not every recovery-folder writer is journaled: Clear
  All's own confirmation says the collection can be restored manually from the Windows Recycle
  Bin, which puts files back with no journal row, and so can a copy, another tool or another
  machine on the share.
- `assess_recovery_capacity_for(settings, root, planned_file_count=, planned_bytes=)` is the one
  settings-driven write check. `service._recovery_capacity` and the desktop's
  `BackupControls.assess_recovery_capacity` (Review's Apply, the cover writes) both call it, so a
  desktop write follows `recovery_usage_check` as the automation service's writes do:
  - `background_refresh` answers from the last walk plus what was reserved since (stale figures
    only with the headroom; near a limit, without figures, past the hard maximum age and before a
    refusal the folder is walked first);
  - `walk_every_check` keeps a live walk per write.

  The desktop and automation Review manifest builders expand, make absolute and normalize the
  configured backup directory lexically. The manifest, journal and receipt keep its drive or
  share spelling. The write plan checks both roots for overlap using the mapped share when their
  anchors differ. Older Undo and recovery checks use each record's original backup path and
  exact-byte verification. Capacity measurements can be reused across the mapped and UNC
  spellings. Cleanup groups journal references to both spellings after checking they identify
  the same directory, and preserves a directory still needed by any journal entry.

  Without that reuse every desktop Apply would walk the whole folder first (measured on a NAS
  recovery folder of 80,144 files in 81,367 folders: a plain walk took 323 s, and an Apply waited
  2.5-3 minutes for a 1.8 s write).
- `measure_recovery_usage` (Settings > Backups and recovery's background usage walk, at start and after writes)
  leaves its walk in the checks' cache (`_remember_walk`, unless a later walk stored newer
  figures; what was reserved since it began stays reserved), and
  `BackupControls.warm_recovery_figures` starts a background walk (`warm_recovery_usage`, on its
  own thread) when Review opens and the figures are older than the checks reuse them.
- Stored figures (0.9.7, `application/recovery_ledger.py`). The figures used to live only in
  each process, so every restart, deploy or take-over began with none, and the first preview
  waited for a whole count (about 107 s on a NAS folder of 176,000 files). A process that writes
  now keeps a ledger: the API and MCP servers and an `automation call` (`cli._keep_recovery_figures`)
  and the window (`ui/app._run_desktop`, not in Safe Mode). One `app_settings` row per folder
  (`recovery_usage:<digest>`) holds:
  - `counted`: the newest count, with wall-clock start and end, files, bytes and the program;
  - `programs`: per program token, the room its reservations hold since its count, with the
    first and last reservation time and a sequence number (an older update never replaces a
    newer one);
  - `not_counted_since`: when a write was let through without its room stored;
  - `database`: the database file's volume and file number.

  The rules that keep the limit as safe as before:
  - Only the program that writes stores anything. While its writer lease does not admit its
    writes, updates wait in memory (`RecoveryLedger.writing`), and the ledger never takes the
    lease for them. A store checks the lease first, then opens `BEGIN IMMEDIATE` and checks the
    live lease row under it (`db/writer_lease.begin_as_writer`). It never takes the lease from
    inside its own transaction: the guard's take would wait on that very transaction (review
    fix; the window kept a ledger whether or not it wrote, and locked the database for the
    whole busy timeout, again and again).
  - `_reserve` stores an allowed write's room before the check returns. The room holds 15 more
    writes like it for 60 s, so most writes need no write of their own (`_credit`,
    `_STORED_HELD`, `_CREDIT_HELD`); a store made while the last one still holds its minute holds
    four times as many (60 at most), never more than the check's headroom share of a limit. When the room
    cannot be stored, the row is marked `not_counted_since`; when even that fails, the check
    refuses with a transient error.
  - A program that does not write (the window beside a writing server, a writer still
    recovering) holds the room in memory only, as 0.9.6 did: no store, no take of the lease, no
    refusal. The window's Rename checks before it hands the rename to the server. When the
    program takes writing, its ledger stores what waits, or marks the figures, after
    `on_acquired` has verified the acquisition and before any of its writes is admitted
    (`WriterLease.before_admitting`, `RecoveryLedger.store_waiting_now`). The hooks go to the
    acquiring thread only, with its callback. An acquisition its verification lets go writes
    nothing. These stores, and the background writer's, wait at most 250 ms for SQLite's writer
    slot (a hook may run inside a write's guard or on the heartbeat). What can be neither stored
    nor marked stays in memory, is logged, and the background writer tries again; no write is
    held back or refused because of it (review fix, round 4: holding writes back made a write
    that opens with `BEGIN IMMEDIATE` wait on its own lock while the database stayed locked).
    The leftover risk: should the program then crash, the next writer reads figures missing
    that room. The headroom and the count after every start cover it, as for files added by
    hand.
  - Before a program lets writing go (a hand-over, `lease.stop()`, its closing flush), it gives
    back the room held beyond its writes (`WriterLease.before_releasing`,
    `give_back_held_room`); room known stored before is no longer taken as stored. A crash
    leaves at most that held room, counted by the next program until its own count.
  - Speed (a deliberate exception to the 1.3x rule for one function): a write's recovery check
    in the writing program now stores its room about once per 60 writes in a fast burst (one
    synchronous commit). Back-to-back checks with nothing written between them (the review's
    speed probes) keep their median, but their mean rises from about 0.2 ms to 0.4-1.4 ms. The
    write path as a whole stays within 1.3x. Per file, 200 synthetic MP3s in a local temporary
    library, each previewed and applied through the real isolated transaction, 0.9.6 against
    this part running as the automation server (writer lease and stored figures), two runs each:

    | Step (ms per file) | 0.9.6 median | 0.9.7 median | 0.9.6 mean | 0.9.7 mean |
    | --- | --- | --- | --- | --- |
    | Preview's recovery check | 2.66-2.71 | 2.79-2.81 | 2.58-2.63 | 2.80-2.84 |
    | Apply's recovery check | 1.84-1.89 | 1.90-1.94 | 1.82-1.89 | 2.36-2.47 |
    | Whole preview and Apply | 328-358 | 336-350 | 367-381 | 379-380 |
  - Writes whose room is not reserved mark the row `not_counted_since` (`_not_counted`). These
    are the window's checks with the limits off, `walk_every_check`, and a check without
    figures. While the program writes, the mark is stored before the write starts, or the check
    refuses (review fix: it was only queued when the database did not answer); a program that
    does not write keeps it in memory until it takes writing. No count that began before then is
    read or stored again.
  - A clock that went back leaves stored times in the future. Such a row is not read, and the
    next store marks it `not_counted_since` its latest stored time, so no count from before the
    step is read again, even once the clock has caught up. A program running through the step
    sees its wall clock jump against the monotonic one (`_follow_clock`): its own wall times move
    with it, and nothing is known stored.
  - Figures read only from the store (`stored`) are dropped when the row can no longer be read:
    the next check waits for a count, as at a start without figures.
  - A program stores what waits while it still holds the lease (`flush_recovery_ledger(...,
    closing=True)` before `lease.stop()`), and stops its ledger after. Once its lease is stopped
    or its ledger closed, it is closing: a write checked then is refused, and room counted
    without a check is logged as uncounted, never taken as stored.
  - `_sync_stored_figures` runs at most once a second per folder, and always when a check has
    no figures, on a refresh or at a warm-up. A process without figures takes the stored ones
    marked `stored`. A newer count stored by another program replaces its own, with its
    reservations made since that count began. The room other programs hold since the count
    began is counted in `reserved()` (`others`).
  - Figures marked `stored` are never fresh. They answer only within the headroom and the
    check's maximum age; otherwise the check counts first. `warm_recovery_usage` always counts
    them again (`reason` `stored`). The API server's start-up count and the window's count do
    that right after a start.
  - `BackupRetentionService.execute` and `execute_clear` lower the stored count by what they
    removed (`count_recovery_removal`). This happens only when the count ended before the removal
    began, and never for a folder at a drive or share root, where a share's recycle bin may keep
    the files inside it.
  - `clear_recovery_usage_cache` renews the program's token, so the room it stored stays
    counted. A rehearsal stores nothing. A row of another database file (restored, compacted or
    moved), one with an unreadable document, or one stored in the future (the clock went back) is
    not read.

  The server's previews (`service._recovery_capacity` with `reserve=False`) answer as the
  window's checks do (`answer_from_figures`): a preview lets nothing through. A check waiting for
  a count is listed in `recovery_usage_state` (`waiting_checks`, `status` "Counting the recovery
  folder: 12,400 files so far"). The window's server previews show it from `GET /v1/status/busy`
  (`ui/server_review_apply.call_showing_recovery_count`). Tests:
  `tests/unit/application/test_v097_stored_recovery_figures.py`,
  `tests/unit/application/test_v097_recovery_figures_beside_the_lease.py` (a writing server and
  a window that does not write, on one database),
  `tests/ui/test_v097_server_preview_recovery_count.py`.
- Tests: `tests/unit/application/test_v0788_recovery_limit.py` (a grid of volumes for the
  invariants, realistic figures, no headroom, tiny and implausible volumes, warnings, refusals,
  the report, the forecast), `tests/unit/automation/test_v0788_recovery_limit_interfaces.py`.

</details>

<details>
<summary><strong>What counts as a write</strong></summary>

- `AutomationService._approval_writes(source, item, album_artist, current=, proposed=)` is the
  change check: a managed tag (`_approval_changes_tags`, the approval's own album artist
  included), written track/disc numbers (`_positions_change`, from the Full Auto item's `current`
  / `proposed`), or only frames the write manages (`_approval_frame_change`): a field the
  decision clears that the file still has, or stale album frames under
  `album_write_original_frames` = `align`.
- Every call site passes `current` / `proposed`: the cover step's single rewrite, the write, the
  rehearsal and `full_auto_plan`.

</details>

<details>
<summary><strong>Album artist at write time</strong></summary>

- `_manifest_album_artist` is shared by the manifest and Full Auto's planned value
  (`value_convergence` on `CollisionSafeMutationManifest`).
- `_decision_album_artist(candidate_id=)` covers:
  - a `manual-values` album artist, written as given (`_reviewer_album_artist`);
  - Various Artists for a VA-credited release (`_various_artists_release`,
    `release_identity.candidate_is_various_artists_release`, from the stored payload's release
    `artist_credit`);
  - a joint album's whole joint credit (`album_artist_joint_album`, *Joint album's album artist*:
    `release_album_credit.joint_album_artist` / `payload_joint_album_artist`,
    `fifth_set_rulings.with_joint_album_artists`, `release_identity.candidate_joint_album_credit`,
    `AutomationService._joint_album_credit`; payloads store `artist_credit_names`);
  - the release's own credit (`release_identity.candidate_release_album_credit`);
  - the release's credit over a raw Various Artists on the act's own album
    (`album_artist_various_on_artist_album`, `release_identity.candidate_artist_album_release`);
  - a charity ensemble's Various Artists (`album_choice_charity_ensemble`);
  - the plain Plex name (`album_artist_accompaniment_credit` = `plain_name`, *Orchestra in the
    album artist*: `plain_album_artist`).
- Identification's proposals carry album artist Various Artists for a VA-credited release. The
  desktop's manifest applies the same rules (VA release, joint credit, release credit).
- The plain-name rule runs again after `_converged_album_spelling` in `_build_file_manifest` and
  in the desktop manifest.

</details>

<details>
<summary><strong>Spelling convergence</strong></summary>

- `service._approval_values` records the album title in the Library's spelling
  (`_converged_album_spelling`, `application/album_spelling.py`; setting
  `approved_album_spelling`); the manifest converges only the album artist. Apply writes the
  approved title, artist, album and date exactly, which `_require_durable_review_authority`
  compares; the desktop records the converged artist and album in its approval values
  (`_converged_approval_values`) for the same reason.
- `_converged_album_spelling` passes `scope`, `same_artist` and `owner_spelling`
  (`application/album_spelling.py`: `same_act`, `owner_order_spelling`, `musicbrainz_same_artist`,
  `owner_spelling_order`). Settings `album_artist_convergence_scope` = `same_act` (an album artist
  converges only within one act) and `album_artist_convergence_spelling` = `owner_order` (one act's
  spelling follows the configured spelling order, not the majority).
- `application/credit_spelling.py`: `LibraryArtistSpellings` (one grouped read of
  `inventory_records`' two artist columns, look-alike spellings left out),
  `library_credit_spelling` (authority, key, nickname, diacritics, alias),
  `converged_credit(..., current=, file_name_credit=, keep_credited_names=)` (the written file's
  own spellings excluded: `excluding()`), `credit_from_file_name`, `near_library_spelling`,
  `LibrarySpellingCache` (5 minutes). `AutomationService._converged_artist_spelling`
  (`_approval_values(path=)`) and the desktop manifest call it; setting
  `approved_credit_spelling`. Dashes count in `_primary_spelling` (source `dash`).
- Preferred spellings (`artist_name_preferred_spellings`, *Band's preferred spellings*):
  `_converged_artist_spelling` / `_artist_identity_has_canonical` / `_preferred_spellings`; in the
  authority `domain/artist_names.PreferredSpellings` (`remap`, `key`, `digest` in the model cache
  key),
  `build_model(preferred=)`, `_decide(preferred=)`, `_style_variant` kind `preferred_spelling`;
  `artist_name_operations.preferred_spellings_of`.

</details>

<details>
<summary><strong>Filename collisions and repeated titles</strong></summary>

- For the two original settings, `_numbered_on_collision`, `_collision_same_audio`, `_repeated_title_track` and
  `_report_numbered_name` (`build_collision_safe_mutation_manifest(numbered_name=)`): a taken
  name is either a duplicate or gets a numbered name (setting `tranche_filename_collisions`); a
  repeated title is numbered under `title_repeat_suffix`. `audit_title_repeats` backs
  `library.title_repeats.audit`.
- For an explicit choice, `TakenNames` checks the proposed destination, the current batch
  and the inventory. A missing comparison leaves the rename out under `compare`.
  Review builds the companion moves against the proposed name. Full Auto binds the
  source, occupied name and alternative in `numbered_names` before research. A repair
  that must shorten a path checks the resulting path again before recording intent.

</details>

<details>
<summary><strong>Cleared fields</strong></summary>

- `domain/cleared_fields.py` (clearable: date, genre, track, disc). The append-only
  `review_decision_clears` (`review_repository.record_decision_clears` / `decision_clears_for`)
  holds one row per decision, written in the decision's transaction; its insert guard accepts only
  a sorted JSON array of distinct clearable names.
- `ManagedID3Values.cleared` (serialized only when set); the manifest builders (service and
  desktop) read the decision's clears; the `file_transaction_events` guard binds a file Apply
  whose manifest clears fields (`managed_values.cleared`) to exactly the fields its decision
  recorded.
- `plan_album_frames(date_cleared=)`; `tag_preservation.before_state_document(early_fields)`.
  Writes that clear keep their backup (single apply, rewrite, bulk apply, isolated writes).
  Setting `reviewer_values_clear`.
- `renew_approved_candidates` distinguishes explicit Keep and date choices from fallback
  values. It compares the removal set before reusing an unused decision, records the new
  binding and reads it back in the same transaction. A mismatch aborts renewal before writing.
- `application.backup_policy.requires_review_backup` protects each member even when the
  batch policy allows release. The desktop counts the exact manifests and always confirms
  removals. `covers_waiting_after_apply` reads the committed tag receipt for that candidate
  and destination. It carries the backup requirement through the cover write and retries
  without granting any new write permission.

</details>

<details>
<summary><strong>Album frames</strong></summary>

- `album_write_original_frames` = `align` (*Compilation frames on an album write*): an album
  write sets the original-date frames to the album date and clears the compilation flag and a
  Various Artists album-artist sort, except on a VA original.
- `domain/album_frames.plan_album_frames` (`AlbumFramePlan`; `date_cleared=`, `without_date=`) and
  `audio/album_frames` (per-format apply, verify and `read_album_frames`).
  `ManagedID3Values.album_frames` is the last field and is serialized only when set.
  `tag_preservation` classifies the frames, scopes them in `metadata_scope` and gives them
  before-state priority.
- MP4: `_mp4_values` (bool, int, tuple); ASF: `apply_asf_album_frames`,
  `asf_album_frames_written`, `domain/album_frames.ASF_NAMES`; `frames_status`
  (`unsupported_format`).
- Dateless albums: `AlbumFramePlan.align_original_date` (named in a manifest only when False);
  every format's apply and written checks guard it. Setting `album_frames_without_date`.
- The rewrite of stale frames: `automation/stale_frames_operations.py` (preview, execute per file
  with `_other_change`, a Plex step, undo; `library.stale_frames.rewrite.preview` / `.execute` /
  `.undo`) through `execute_review_apply(retain_backup=True)`; setting
  `stale_frames_rewrite_consolidate`.

</details>

<details>
<summary><strong>User rating and play-count frames</strong></summary>

- `domain/user_frames.py` (identities, normalization, `plan_user_frames`) and
  `audio/user_frames.py` (`read_user_frames`, per-format apply and verify).
- `ManagedID3Values.user_frames` is written by the ID3, MP4, Vorbis and ASF writers; APEv2
  refuses. The preservation invariant classes them as `user_frames:<identity>`.
- `isolated_writes`: a `user_frames` write keeps its backup.

</details>

<details>
<summary><strong>Isolated writes and refusals</strong></summary>

- `IsolatedMetadataWriter.write` records each decision and snapshot in its own transaction
  (`decision_refused`) and leaves first-round `changed_since_preview` and `source_unreadable`
  files out.

</details>

<details>
<summary><strong>Empty ID3 text frames</strong></summary>

- Mutagen's `save_frame` returns `b""` for a `TextFrame` whose `str()` is empty, so such a frame
  (for example a TCOP holding only `01 FF FE`) would vanish.
  `audio/tag_preservation.empty_text_id3_frames` finds the raw frame (through the raw ID3 frame
  walk `_raw_id3_frames_in` and a lone-frame load, `_lone_frames`);
  `audio/id3_writer.keep_empty_text_frames` puts it into `unknown_frames` when the loaded frame is
  still empty and its item is unmanaged (`id3_frame_item`, `scope.manages`).
- Called in `stage_id3_copy`, `rehearse_id3_write` and `replace_artwork_in_staged_copy`, after
  `keep_unparsed_frames`; like the unparsed frames, it keeps the tag's own version
  (`_safe_output_version`).

</details>

<details>
<summary><strong>Written-twin conflicts</strong></summary>

- `written_twin` conflicts include `hits_compilation_album`, `classical_va_excerpt` and
  `va_album_track_artist`. `WrittenTwinRepository.inventory_available` lets `_twin_of_record` skip
  a twin whose file is gone.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Full Auto, tranches, batches and operation runs](full-auto-and-runs.md) · Next: [Artwork](artwork.md)
