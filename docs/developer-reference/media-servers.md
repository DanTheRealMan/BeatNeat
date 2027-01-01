# Media server integrations

**[Developer reference](../developer-reference.md)**

This page describes the settings, receipt and networking boundaries for Jellyfin, Emby, Navidrome,
Lidarr and JRiver Media Center. The [user guide](../user-guide/media-servers.md) explains setup and retry.

## Settings and scope

`config.UserSettings` holds four opt-in connection settings. They start off with empty addresses
and mappings. `application/media_server_settings.py` validates the address syntax and resolves
paths lexically. Windows and UNC path comparisons are case-insensitive, POSIX comparisons are
case-sensitive, and the longest matching local root wins. Each mapping must match whole path
components. A tied or unsafe path is ineligible for lookup or refresh.

The credential reference derives from the server type and the SHA-256 of its normalized base URL.
The resolver looks up that entry in the operating system's keyring only when it has an eligible
request. Profile v93 lists all four settings in `V0848MS_MACHINE_LOCAL_FIELDS` and carries forward
the portable field set from v92.

## Local evidence for future comparisons

These helpers are internal, not new operations. They open no connection, request no
scan and change no Library or server records.

- `application/inventory_album_splits.py` compares **only** explicitly selected Library
  IDs and paths, from two to 256 songs. The last successful, current-format inspection
  supplies album, album artist and date. Missing tags, stale rows, absent records and
  failed reads stay distinct. No agreement is possible unless every song has the value.
  The inventory does not supply a verified release ID or a server album.
- `domain/media_server_album_splits.py` can also compare caller-verified native credits,
  release IDs and Jellyfin or Navidrome album groups from one server and library.
  Do not pass IDs from a reader that silently drops invalid values. Unknown is not a
  second album. Different tags are not evidence of a server split. Even a complete
  match between two groupings does not prove the cause or authorize a merge.
- `application/moved_music_folder.py` compares a pair of single-root audio manifests by
  relative path, length and full SHA-256. Supply every inventory row under **both** paths,
  including unreachable records. `folder_records` checks loaded current keys and the
  saved folders that answered. A copy, overlap, partial scan, reused hash, collision or
  one unmatched song prevents a whole-folder match. The caller must independently prove
  both scans were exhaustive and link-free. A completed manifest alone cannot prove that.
  The result pairs original IDs with evidence. It neither relinks a folder nor transfers
  reviews, write permissions or history.

## History warnings before a write

`application/move_warnings.py` uses enabled connections with a configured address.
Each server's mappings restrict the warnings to matching original audio paths.
Without mappings, the warning counts all affected songs. Refreshes still require
an exact mapping. The preview reads local settings once per plan. It never probes a server or opens a credential. It compares path spelling
exactly, including case. The editor supplies actual field differences and Apply
compares effective values after locks and position rules. A companion image or
a retained copy adds no song to the count.

[The two risks](../user-guide/media-servers.md#before-a-song-moves-or-its-tags-change)
reflect three synthetic test rounds with two users on Jellyfin 12.4.0 and Emby
4.10.3.0. Full scans and file notifications agreed. Jellyfin kept plays when it
scanned the moved file before a separate tag edit.
[Jellyfin's audio identity code](https://github.com/jellyfin/jellyfin/blob/master/MediaBrowser.Controller/Entities/Audio/Audio.cs#L91-L116)
uses song tags for a user data key.
[Emby's playlist guide](https://emby.media/support/articles/Playlists.html)
explains why playlist paths must resolve. Neither promises identical behaviour for
all servers. The warning does not inspect or repair server history.

The [Full Auto preview](../automation/full-auto.md#jellyfin-and-emby-history)
binds the applicable policy and paths to its confirmation. Possible moves wait
before provider work. For Emby in-place edits, the approval path checks the five
projected fields after research. Settings profiles omit this machine's permission.
The desktop's per-session acknowledgements only affect repeated Immediate Apply
prompts.

## From a write receipt to a refresh

The desktop Overview runs the existing connection tests for enabled servers. Refresh after
writes confirms the preview and checks it again before sending. A receipt count shows how
many writes were considered. Only the server replies establish acceptance. Manual Navidrome
scans limit the wait for confirmation to a minute. A timeout leaves the proof unchanged.

`automation/media_server_operations.py` coalesces nested write results at the outer operation
boundary. A result only supplies candidate receipt IDs. `db/media_server_receipts.py` reads the
exact projected journal evidence and derives the media paths and events from that evidence.
`application/media_server_refresh.py` maps those paths independently for each enabled server.
Desktop Review, filename and artwork controllers that write directly submit their completed
receipts to the same reader through a background task.

The reader checks for a current Undo of each Apply, including every member of a bulk write.
For file and artwork journals, only an Undo can have a parent. The lookup names the Undo kind
explicitly so SQLite can use the partial parent indexes from migration 0056. Omitting the kind
causes a full journal scan per receipt before the server follow-up can start.

The reader covers completed Review and bulk Apply, filename changes, artwork and tags written to
a media file, conversion, verified audio repair, audio leveling, per-file removal and exact
managed restore. An album-leveling member needs its completed album owner. A restore must match
its managed removal parent and current same-path journal state. Companion-only writes, folder
artwork operations and interrupted recovery use their own workflows.

The automation result includes a separate `media_server_refresh` report when there is eligible
evidence. It carries per-server outcomes and keeps the confirmed write result. The shared
`media_servers.refresh` operation accepts `operation_ids`, a list of 1 to 256 exact write
receipt IDs. Both `media_servers.refresh.preview` and `media_servers.refresh` accept an optional
absolute local `folder` that narrows the projected changes lexically. That filter never reads the
folder or widens the scope of an exact receipt. The preview counts requests from the same mapping
and batching functions used when sending them. Lidarr is an advisory check. Any last reply is the
saved server-wide status, so it cannot establish whether that server accepted a particular receipt.
[Automation reference](../automation.md)

### Which tag fields a write set (0.8.64, bus 0120, 0121)

A media server that reads a rewritten file again (JRiver's single-file import now; Plex or any
other later) may let the file's value replace one it holds only where BeatNeat's write set
that field. Everything else it holds is put back. The seam that says which fields a write set is
server-neutral:

- **Recorded at commit time, in the write's own journal.** A writer stores
  `media_fields_set.document(fields)` under `media_fields_set` in the payload of the events
  that commit the write. It is never reconstructed later, so it can't drift from what was
  written. A metadata write (`file_transaction_events`, also each member of a bulk write)
  records it from PREPARED on, carried to COMMITTED; an Undo records the fields of the write
  it undoes, since it puts each of them back. `db/file_transaction_repository` accepts the key
  only with a valid document.
- **The names** (`application/media_fields_set.NAMES`): `title`, `artist`, `album_artist`,
  `album`, `track`, `disc`, `date`, `genre`, `composer`, `publisher`, `comment`, `lyrics`,
  `rating`, `play_count`, and `other` for fields the write set that have none of these names
  (MusicBrainz identifiers, ReplayGain, work and movement, BPM, key, mood, involved people, a
  compilation flag). A server maps the names to its own fields and treats any field of its own
  without a mapping as possibly set while `other` is in the set.
- **What a metadata write sets** (`fields_set_by(ManagedID3Values)`): a tag-patch write the
  fields it binds; a lyrics-only write `lyrics`; a loudness or musical-tag write only `other`;
  a full write always the eight core fields (written or removed), plus `composer` and
  `publisher` when it names them, `comment` for `remove_copied_v1_comment` or an exact ID3v1
  comment, `rating` and `play_count` for the rating and play-count frames its `user_frames`
  carry (POPM is both), and `other` for the rest.
- **Read back per path**: `media_fields_set_for_operation(factory, operation_id)` gives each
  library path the receipt still reports as written (created or modified) with its recorded
  fields. A path the receipt reports **without a record is unknown**: the server reports that
  change in plain words and never reads the file again or puts anything back. That is the
  default for every writer that doesn't record yet, and for any writer added later.
- **Writers confirmed to set no tag field** (they record the empty set):
  - **Filename renames** (`filename_rename_events`, the content-mismatch extension rename
    included), Apply and Undo: a rename moves each file's bytes unchanged. Every event of
    the transaction carries the record (its payloads must be equal), and an Undo records
    it only when its Apply did, so a rename journaled before 0.8.64 stays unknown.
  - **Managed restores** (`duplicate_recovery_events`, `duplicate_restore`, recorded on
    `COMPLETED`): the original file goes back byte for byte, verified against its
    recovery hash, and the real-install runs found it byte-identical every time.
  - An extension change that follows a real format change is a **conversion**, never a
    rename: conversions stay unknown.
- **Writers still unknown in 0.8.64**, to confirm one at a time: artwork
  (`artwork_transaction_events`), lossless and format conversions
  (`lossless_conversion_events`, the format-conversion journal), audio repairs and leveling
  (`audio_repair_receipts` and the repair journals), a restore from a backup copy or one
  finished by recovery, and duplicate removals (which name no written file).

## Network boundary

`providers/server_endpoint.py` parses the configured origin and optional fixed path prefix.
It accepts plain HTTP only for private or loopback addresses. The bounded transport classifies
and pins every resolved address for that request. HTTPS validates the certificate and hostname.
`providers/media_server_http.py` confines the request to the configured origin and prefix,
refuses redirects, ignores ambient proxies and returns a sanitized error.

| Server | Endpoint and scope |
| --- | --- |
| Jellyfin | `POST /Library/Media/Updated` sends exact mapped file events to the library monitor. |
| Emby | `POST /Library/Media/Updated` sends the same bounded set of mapped path and event pairs. |
| Navidrome | Verifies `formPost`, and `apiKeyAuthentication` for a player key, without a credential. Authenticated POST bodies carry the player key or a salted proof of the older password for `tokenInfo`, `getUser`, `getScanStatus` and `startScan`. |
| Lidarr | `GET /api/v1/config/metadataprovider` and `GET /api/v1/rootfolder` read settings and roots for the advisory check. |

Jellyfin and Emby choose the scope and timing of their scans after they receive the notifications.
Navidrome's Check and scans verify that a player key belongs to the configured account and that
the account may scan. The key has its own keyring entry for each address. The password that 0.8.65
stored under the older entry signs in until a key exists, and is never sent as a key
(`navidrome_password_reference`). A certificate trusted for `navidrome` is pinned as for JRiver.
[Jellyfin controller](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/LibraryController.cs#L610-L618),
[Emby API](https://dev.emby.media/reference/RestAPI/LibraryService/postLibraryMediaUpdated.html),
[Navidrome Subsonic API](https://navidrome.org/docs/developers/subsonic-api/)

### One scan after the last write (0.8.67)

The journals record completed writes. To notify Navidrome afterwards,
`automation/navidrome_operations.py` only wakes a thread in the program that holds writing:

- 15 seconds after the last write, and 180 seconds after the first at the latest, it runs one
  attempt of `application/navidrome_scans.py`.
- The thread ends with the writer lease. The next program that takes writing looks at the same
  journals and goes on there.
- `media_servers.navidrome.scan` (**Scan now**) runs the same attempt as a run and waits for one
  that is going on.

An attempt reads the journals' positions, waits until the scanner is idle, asks for a quick scan of
everything and waits for a `quick` or `full` scan to finish without error. Its `lastScan` must
be valid and strictly later than the previous instant, if there was one. The
answer to `startScan` proves nothing. Only then is the row in `navidrome_scan_state` advanced to
the positions that were read before the scan. A folder whose old file date came back through an
Undo is then read again in full (`full-selective`), because a quick scan skips it.

`application/navidrome_moves.py` keeps a move out of a folder while that full reread runs.

### New tags after a move

For a mapped selection, `unread_navidrome_moves` checks journal positions once for the
group. Both this check and the selective scan guard use the same four journals in
`db/navidrome_moves.py`. They cover **Rename only…**, Apply, Format conversion, the WAV and
SHN to FLAC preset and their Undo operations. A conversion counts as a move when it
replaces the original at a different path. Copies and in-place changes keep their paths.
The check follows each changed operation back to its first event, so a scan taken before
publication cannot cover a later move. Only files with outstanding moves need their
original tags read.
`application/navidrome_identity.changes_song_identity` compares the release-track ID
first. Without one it checks the album ID, disc, track number and title. If the album
has no ID, the album artist (or artist), album title, version and date identify it.
A recording ID alone cannot establish a match.

Review and tag previews name affected paths in `navidrome_unread_moves`. A smaller group
requires a new preview. The separate `navidrome_write_now` choice binds the loss to the
affected files. A refused check leaves the approval available. Full Auto defers identity
changes before the combined cover and metadata write. Credit, release ID, artist name
and duplicate metadata repairs refuse the group before writing if its identity would
change on a path Navidrome still needs to read.

### New tags before a move (0.8.67)

A song whose tags and place both change between two scans gets a new identity in Navidrome. The
lab (0.65.0) kept every play when the tags were read before the move.

- `metadata_mutation.tags_before_move` turns a planned write into one that keeps the place, and
  remembers the new place in `moves_after_navidrome`. It does nothing while Navidrome is off or the
  file is in no mapped folder. A numbered name, a path too long to keep and a change of capital
  letters keep the single write with its warning.
- `automation/move_after_tags.py` runs after the tags are committed. It asks for one proven scan
  (`NavidromeOperations.read_before_moving`, 120 seconds at most) and then calls the same service
  as **Rename only…**. Only a file whose standard name is still the confirmed one moves. Stop is
  checked again after progress and before recording rename intent.
- `application/rename_after_apply.py` checks the rename's source size and SHA-256 against the
  committed Apply or its linked saved cover. Full Auto supplies the approved source for a
  filename-only change and the exact companion files its preview listed. A playlist change
  or an unconfirmed companion move needs a separate review via **Review > More > Rename only…**.
- Nothing is stored. When the program ends in between, the files stay where they are.
- The preview's `confirmation_id` covers the new places.
- The rename's receipt names the Applies it finished (`follows_apply`). Playlist publication and
  recovery preserve this link. At restart the desktop can rebuild the original Undo from that
  link after verifying the moved files, return paths and backups. When other files moved in the
  same rename, Undo says which step to undo first.
- Undo checks every backup. For a mapped return or unread move, `changes_song_identity`
  compares the applied fields against the original tags in the backup. If restoring those tags
  affects song identity, Undo checks Navidrome before reversing the rename and rechecks file
  identities after waiting. A second scan must cover the return before restoring the saved
  cover or tags. If this scan fails, the rename's committed Undo keeps a retry from repeating
  the move. When a saved cover remains, Activity verifies its link to that Apply, the
  committed bytes and both backups before offering Undo again. The desktop and service
  use `prepare_bulk_undo` to restore linked covers before undoing the batch's tags.
- `removed_copies` finds songs whose album artist, album, disc, number and title equal those of an
  unavailable record in a mapped folder. They stay unless `navidrome_unread` is `move`.
- `read_tags_first` and `read_moves_first` guard the other order: a rename after new tags, and new
  tags after a rename. Both read only the journals' rows since the last proven scan.

Callers: `review.apply.execute`, `review.apply.bulk_execute` and the album Apply, Full Auto (one
rename per album, after the run's last tag), the desktop (`ui/navidrome_moves.py`), and
`library.rename.execute`. `navidrome_unread` is `leave` (default) or `move`.

`media_servers.lidarr.check` compares mapped library paths with Lidarr's configured roots and
reports its tag-writing mode when they overlap. The warning distinguishes the import-only modes
from ongoing synchronization. An unknown response or failed request leaves the check
inconclusive.
[Lidarr v1 OpenAPI](https://raw.githubusercontent.com/Lidarr/Lidarr/v3.1.6.5079/src/Lidarr.Api.V1/openapi.json),
[Servarr settings reference](https://github.com/Servarr/Wiki/blob/master/lidarr/settings.md#write-metadata-to-audio-files)

## JRiver Media Center (0.8.63, phase 1)

JRiver is the first program BeatNeat changes, not only notifies. Every change has an exact
preview, a verified backup and Undo, and the client never sends a tag field or JRiver's library
delete.

| Module | Role |
| --- | --- |
| `providers/media_server_jriver.py` | The MCWS client: `Alive`, `Authenticate`, `Library/Fields`, `Files/Search`, `File/GetInfo`, `File/SetInfo` and `Library/Import`, and in phase 2 `File/Delete`, `Playlists/List`, `Playlist/Files`, `Playlist/Clear` and `Playlist/AddFiles`, through `MediaServerRequester` with JRiver's URL-parameter allow-list. The token is held in memory and a refused token logs in again. |
| `application/jriver_follow_up.py` | The follow-up: waiting, exact preview, send with the verified backup, Continue and Undo. |
| `application/jriver_library.py` | The Test, the read-only Check and the history copy, folder by folder. |
| `automation/jriver_operations.py` | The operations, the health record for Home, and the API server's two monitors. |
| `db/media_server_follow_up.py` | The follow-up journal and the history copy (migration `0150_media_server_follow_up`, above 0.8.62's `0140_plugins`; a kept follow-up refuses a downgrade before its first step). |
| `domain/listener_history.py` | The rating and play carry policy shared with Plex, and the star scale. |
| `providers/tls_pin.py` | One approved self-signed certificate pinned by SHA-256. |

### The "don't touch the file" flag

`File/SetInfo` takes `Dirty=0` on **every** field change (`DIRTY_FLAG`). Without it, a field
change marks the file dirty, and with "Update tags when file info changes" on JRiver rewrites the
file's tags (seen on MC 34.0.71). `support_for` refuses every field change on a build before
`FIRST_FLAG_BUILD` (MC 34.0.15, from JRiver's release notes) and allows field changes only on a
build in `VERIFIED_FIELD_WRITE_BUILDS`, an exact build checked on a real install for no media
change. MC 34.0.71 is in it: with Update tags on, one field per call with `Dirty=0` wrote Rating,
Number Plays and Last Played to an mp3, a flac and an m4a and re-pointed each format's file name,
and no file changed.

**One field per call.** With Update tags on, MC 34.0.71 ignores `Dirty=0` on a `List=CSV` change
of several fields and rewrites the file's tags, while each field sent alone with `Dirty=0` leaves
the file alone. So `set_fields` sends the file name first, then Rating, Number Plays and Last
Played, each in its own call, and `JRiverClient._send` refuses any `File/SetInfo` that isn't one
writable field by key with the flag (`List` isn't even in `QUERY_NAMES`). The fake server counts
a CSV list as a violation. A change cut off between two fields leaves each field either as backed
up or as sent: Continue checks that against the `ENTRY_BACKUP` and sends only the rest, and Undo
accepts the same mixed state and restores only the fields still changed. A field with any third
value means the entry changed in JRiver, and the line is refused or left alone.

Media Network answers any change from a session that isn't a logged-in write user (no token, an
expired token or the anonymous one) with HTTP 401 and "Changes are only accepted from
authenticated clients", so a 401 during a change can't tell an expired token from a read-only
one.

**One token per computer.** On MC 34.0.71 (2026-11-29) two write log-ins from one computer got
the same token, and a log-in with no credentials answered that same token turned anonymous: the
write session's next change got 401. So the Check's "Everyone can read" probe
(`JRiverClient.everyone_can_read`, the only log-in without credentials BeatNeat sends) runs
before the Check's own log-in, under the follow-up lock (`JRiverFollowUp.locked()`, held by every
send, Undo and playlist repair of that `JRiverFollowUp`), and a client that already held a
session logs in again right after it. A probe from another process, another `JRiverFollowUp` or
another program can't be held back: the change it hits gets 401 and isn't applied, the client
logs in again (which makes the token a write user's again) and raises `JRiverTokenRefused`, and
`_run_one` reads the entry again from its backup and sends the rest. Refused again, the
follow-up pauses (journaled `STOPPED`, reason `token_refused`) with the line's backup kept,
and Continue picks up there. An Undo it hits ends early ("Undo again to finish").

**A send JRiver cuts off pauses its own run.** Every long job has Start, Pause, Continue and
Cancel. `_run` answers `status` `paused` for a Pause and for a send JRiver cut off (it
didn't answer, or refused the sign-in twice in one entry); for the latter `_self_pause`
adds `paused`, a `stop_reason` in `runs.SELF_PAUSE_REASONS` (`jriver_not_answering`,
`jriver_sign_in_refused`, and since 0.9.9 `jriver_playlist_short`) and a plain `message` ("JRiver
refused the sign-in twice; Continue tries again."), reported as the run's current text too, so the operation run ends `paused`
and Activity's and Home's Continue send the same confirmation again. A Continue while JRiver
still doesn't answer stays paused. The waiting preview (`_paused_offer`) offers the oldest
paused batch first, with its unfinished lines and its own confirmation, before any other
change is previewed, and `MediaServerPrograms.preview` returns it alone; Send waiting changes
shows it with Continue. The journal keeps its `STOPPED` name for a paused batch.

Every change is read back. A change to the value a field already holds answers HTTP 500
`<Response Status="Failure" Information="No changes."/>` on MC 34.0.71 (the message is an
attribute, not an `Item`). `set_fields` takes exactly that answer as done only after a read-back
of the entry shows the field holding the value; any other failure, or a read-back that shows
something else, raises. The same answer to `Playlist/Clear` is done only when the playlist reads
back empty; to `Playlist/AddFiles` (an append always changes a playlist) it's a refusal. A
`File/SetInfo` with an empty `Value` clears the field (Rating and an own field, checked on
34.0.71 with the files untouched).

### The follow-up journal

`media_server_follow_up_events` is append-only (the insert guard checks the index, the first
event and each transition; update and delete are refused). One follow-up holds at most 100 lines:

- `STARTED`: the receipts and their changes, without any request to JRiver.
- `PREVIEWED`: the lines, read from JRiver, a confirmation id and its expiry (one hour).
- `ENTRY_BACKUP`: the entry's values read just before its change, read back from the journal.
- `ENTRY_APPLIED`, `ENTRY_REFUSED` or `ENTRY_FAILED`: the read-back result.
- `STOPPED`: the journal's name for a paused batch (a Pause, a dropped connection, a sign-in
  refused twice); Continue resumes at the first unfinished line.
- `COMPLETED`, then `UNDO_STARTED`, `ENTRY_UNDONE` or `ENTRY_UNDO_SKIPPED`, and `UNDONE`.

`media_moves_for_operation` in `db/media_server_receipts.py` returns each retiring movement's
(old, new) pair, so a rename is a move and not a removal plus a new file. An Undo receipt's pair
points back, so undoing a file write brings JRiver's entry back.

### The history copy and the current mapping

- A copy row keeps the file's local path and its name in the program. A carry from the copy
  (`HistoryCopyStore.lookup` with the server path the current mapping gives) and the Genre
  explorer's plays (`HistoryConnection.matches`) take a row only when the program named the file
  under the current mapping's server folder: a mapping pointed at another server folder makes the
  old folder's rows no match, and the preview reports `no_history`.
- Kodi's paused copy keeps the mappings it began with; Continue under other mappings, or for a
  copy that is no longer open, starts a fresh copy (the old open one is closed as failed).
  JRiver's checkpoint already binds the mappings and the file scope.

### Rolling back below 0150

- `refuse_downgrade` refuses it, before any step runs, while a follow-up is kept (Undo's
  backups) or while a copy of ratings and plays is running or paused under a run that can
  Continue. Cancel the copy in Activity, or let it finish, first.
- Completed and failed copies are not kept: a downgrade below 0150 discards them, and with them
  the ratings and plays a carry would take from the copy when the program's own entry is already
  gone. Upgrading again starts with no copy until the next daily copy.

### Reads at 190,000 entries

JRiver's search has no paging, so the Check and the copy read the inventory's mapped folders one
by one with `[Filename]="<folder>\"`, keeping only the folder's direct files. An answer over the
1 MB limit (`reason == "too_large"`) is read again file by file. Requests are paced by
`media_server_request_pace`.

### Certificates (answer C5)

`media_server_trusted_certificates` holds one approved certificate per program and address. The
transport takes a TLS context without a certificate authority only together with
`PinnedCertificateCheck`, which runs after the handshake and before any request byte: a different
fingerprint, a date outside its validity, or a host name it was not issued for (unless the owner
approved another name) ends the connection with a plain message. `settings.update` refuses any
new or changed entry; only the desktop Test adds one.

### Seams

- **0.8.61's stored-key Test**: `jriver_probe_request` and `read_jriver_probe` plug into
  `providers/credential_probe.py` (`case "jriver"`, read before the JSON parse). Add `"jriver"`
  to the provider list, with JRiver's Enabled switch as its network rule.
- **Kodi** (below): `NetworkPathMapping` takes `smb://` and `nfs://` server sides; the follow-up
  journal, the history copy, the waiting list, the Home states, `domain/listener_history` and the
  certificate pin take `server="kodi"`.

## JRiver phase 2 (0.8.64): removed duplicate copies

A duplicate removal's write receipt reaches the follow-up like any other (`after_media_write` ->
`refresh_receipts` -> `JRiverFollowUp.queue`). Its `(path, "deleted")` change becomes a
**removed copy** when `duplicate_removal()` finds the receipt's completed `duplicate_remove` or
`library_delete` event in `duplicate_recovery_events` with a `duplicate_run_id`, a
`destination` of `managed_recovery` or `windows_recycle_bin`, and the same path. The change keeps
the copy that receives the history (`duplicate_copies_user_data_target`: the journal's
`duplicate_playlist_target`, or `duplicate_kept_path` for `same_class`). Removed copies go eight
to a follow-up, so a preview still fits one 64 KB journal event.

`_plan_removed_copy` plans, per removed copy:

| Line | When | What is sent |
| --- | --- | --- |
| `report` `carry_off` | `duplicate_copies_carry_user_data` is `off` | nothing |
| `report` `copy_back` | the copy is at its old path again | nothing |
| `carry` (`removed_copy: true`) | the old entry (or the history copy) has history the kept entry lacks | `File/SetInfo`, one field per call with `Dirty=0`: Rating, Number Plays, Last Played and the own fields in `fields` |
| `report` `delete_not_verified` | the build is not in `VERIFIED_DELETE_BUILDS` | nothing (the step waits) |
| `forget` | `jriver_old_entries = remove` (opt-in; the default is `keep`), the copy went to managed recovery, the build is verified | `File/Delete` with `File=<key>&FileType=Key`, never a `Mode` |

The rating and plays merge by `duplicate_copies_user_data_rating` and `_play_counts`
(`domain/listener_history.plan_history_carry`). A kept entry JRiver doesn't list yet gets its
folder imported first and the carry looked up by path, as for a move.

**Own fields** (`jriver_history_to_carry = also_own_fields`, `jriver_own_fields`):
`JRiverClient.own_fields` reads `Library/Fields` and allows a named field only when the library
lists it with a `Type` attribute holding the `User` flag and not `SavedInTag`, and it is not in
`_NEVER_OWN_FIELDS` (JRiver's own fields, the history fields and `MANAGED_TAG_FIELDS`). On MC
34.0.71 each `<Field>` has `Name`, `DataType`, `EditType`, `Type` and `DisplayName` (and
`Expression` on a calculated field), with `;`-separated flags in `Type`: `Rating` is
`SavedInTag;DefaultSearchField`, `Number Plays` empty, a field made with `Library/CreateField`
`User;SavedInTag;DefaultSearchField` and, once its "Save in file tags" is unticked,
`User;DefaultSearchField`. No `Type` means "unknown" (`tag_setting_unknown`); no `User` flag is
`not_a_user_field`. A new user field is saved in tags by default, so it is refused until the
owner unticks that option. Verified on MC 34.0.71 (2026-11-29, `VERIFIED_FIELD_WRITE_BUILDS`'s
evidence comment): a user field not saved in tags, sent alone with `Dirty=0` while Update tags
was on, left an mp3, a flac and an m4a unchanged. The allow-list lives in the client's
session and extends `_refuse_unsafe_set_info`'s writable fields; it is rebuilt for every preview,
send and Undo, so a field JRiver saves in tags since the preview is refused (`field_not_allowed`).
A carry fills only own fields the kept entry leaves empty, at most 1,024 characters of them per
line, so a preview still fits one journal event.

**The `forget` line** (`_send_forget`) refuses unless: the build is verified, the entry still
names the old server path and holds exactly the previewed values, its `carry_n` line is
`ENTRY_APPLIED`, the copy's file is absent at its local path, and no static playlist holds the key
(`_SendContext.places` reads `Playlists/List` and each static playlist's `Playlist/Files
Action=Serialize` once per send; Smartlists are never read). Then the entry's values are the
`ENTRY_BACKUP`, `JRiverClient.delete_entry` reads the entry again and checks the file is gone
through the follow-up's callback, sends `File/Delete` and the entry is read back as gone.
`_refuse_unsafe_delete` refuses any `Mode`/`DeleteMode` with a value, and any shape but key and
`FileType=Key`; `Mode` is not in `QUERY_NAMES`.

**Undo** runs in reverse: `_undo_forget` does nothing when the entry is still there; when the copy
is back at its old path it imports the folder, finds the new entry and writes the backed-up history
(one field per call), provided the new entry has no history of its own; while the copy is still in
recovery the line is left alone and the same copy's carry is left alone too (`held`), so Undo
never leaves the history nowhere. A removed copy's carry is also left alone while a newer carry
onto the same kept entry, still standing, moved one of its fields (`_newer_carry_fields`, over the
carry records read once per Undo; a carry this Undo has already undone no longer counts), so Undo
never takes away a value the newer carry set. Kodi's Undo does the same for the kept song.

**No read of JRiver during a removal.** The duplicate removal preview only adds
`media_server_notes` ("JRiver history will be carried to the kept copy.", shown as a step of the
confirmation) when JRiver is on and Duplicate copies: user data is not Off; Duplicates never
depends on another program being up. `JRiverFollowUp.not_carried` lists, from the journal, the
removed copies a sent follow-up could not carry (`no_history`, or a removed-copy carry refused or
failed) and no later carry gave; for 14 days `JRiverOperations.save_health` turns a clear state
into `history_not_carried`, Home's warning that names the files, and a send returns them as
`not_carried` with a warning. `media_servers_waiting_send` is `destructive_hint=True`.

### Static playlists (0.8.64)

`application/jriver_playlists.py` holds the pure plan: `plan_changes(keys, targets)` gives each
place of an old key to its target at the same position, `[position, from_key, to_key]`, or drops
it (`to_key` `None`) when the playlist holds the target already or an earlier place received it.
`apply_changes` checks every `from_key` is still at its position; `keys_digest` names an order.

**In the removal follow-up**, `_plan_removed_copy` records the old key and the playlist target's
key (`moves`), and `_plan_playlists` reads `Playlists/List` and each static playlist's
`Playlist/Files Action=Serialize` once per preview. A `playlist` line holds the playlist's ID,
name, count, digest and changes; it comes after the carries and before the `forget` lines. On an
unverified build it is a `report` `edit_not_verified` line; Smartlists give one
`smartlists_not_edited` report line; too many playlists for one 64 KB preview give
`too_many_playlists` (the repair takes them).

`_send_playlist` refuses unless the build is verified and the playlist is still a static one with
the previewed digest; then `PlaylistSnapshotStore.save` stores the full order in
`media_server_playlist_snapshots` (migration `0171_media_server_playlist_snapshots`, above
0.8.64's 0170) and reads it back,
the `ENTRY_BACKUP` names it (`snapshot_id`, `sha256`, `count`), `rebuild_playlist` sends
`Playlist/Clear` then `Playlist/AddFiles` in chunks within the URL limit, and the playlist is read
back. A send cut off after the Clear holds a prefix of the new order: Continue adds the rest.
`_undo_playlist` rebuilds the journaled order (an old entry that came back takes its place under
whichever key it has) unless the playlist holds neither state, and leaves it alone while an entry
it held is gone from JRiver.

**A deleted entry comes back on re-import.** On MC 34.0.71 (2026-11-29), after `File/Delete` of
key 50, the file taken away and the same path imported again, JRiver listed key 50 again with its
Number Plays, Last Played and own field as they were before the delete. Its Rating, a field
JRiver saves in file tags, came from the file again: the copy's file has none, so the give-back's
journal shows the revived entry with Rating "" right after the import (`old.values`), and the
give-back wrote 4 back (`old_written: ["Rating"]`); its Undo took exactly that back. The
forget's Undo relies on nothing about the key (`key_map` maps the old key to whatever the search
finds), and when JRiver took the entry back before it, it writes only what the entry reads
empty and the old entry had (a value set in JRiver since stays). The fake does the same
(`revive_deleted_entries`, on by default; `revive_keeps_tag_fields` off).

**A restore gives the carried history back (`give_back`).** Read again on its own, a restored
copy's revived entry would hold the history its carry gave the kept copy, so JRiver would count
those plays twice (with Old entries = Keep the old entry was never removed, so the same holds).
So `queue` turns a receipt's `created` file into a `restored_copy` change when the restore
journal says a Duplicates restore brought it back (`duplicate_restore`: a completed
`duplicate_restore` operation whose `parent_operation_id` is the removal), and
`_plan_restored_copy` plans its folder's `import` and, after it, one `give_back` line for the
removal's carry that still stands (`_sent_carry`: applied, or left by an Undo, and not given
back yet). From the carry's `ENTRY_BACKUP` (the kept entry before), its `ENTRY_APPLIED` (after)
and the kept entry now, `_give_back` takes the carried plays off (plays gathered since stay)
and puts the rating, last played and own fields back where the kept entry still holds the
carried value; anything else stays, each with a plain `not_reversed` reason. A give-back with
nothing to write on the kept entry still goes as a `give_back` line marked `nothing_to_change`:
it writes nothing, is journaled so its carry counts as taken back, the preview's `summarize`
counts it as `taken_back` (in JRiver and Kodi alike), and its Undo changes nothing (older
journals can still hold `not_given_back` report lines, so the settings pages keep their
words). The old entry must hold what it gets back
(`old_targets` and `old_values`: the forget's backup when the old entry went; under Keep, what it
held at the carry, the carry line's `source_now`; the carried values for a line journaled
before that). Where it reads a field empty (a new entry, a field saved in file tags that an
import read from the file again), `_send_give_back` first puts that value back on it, then
the kept entry gives back, each read back, and the `ENTRY_BACKUP` keeps both entries
(`old.values`, `old.wanted`). `_undo_give_back` gives the kept entry the carried history again,
then takes off the restored copy's entry only what the give-back put there and it still holds.

**The give-back's playlist places (bus 0108).** `_standing_places` finds the sent playlist lines
of this removal (its own follow-up's, or a later playlist repair's for this copy), still standing
and not given back, whose changes gave the old key's places away and whose `paths` name the
restored file; the newest one per playlist counts. A line of an earlier removal of the same file
never does: JRiver gives a path's deleted key back, so the re-verify on the fake found the first
removal's held line beside the second's. `_give_back_places` keeps each static
playlist that still holds exactly the order that line left (`apply_changes` of its journaled
snapshot); a changed or missing one gets a `not_reversed` note, and at most
`MAX_GIVE_BACK_PLAYLISTS` (20) go in one line (`playlists`: id, name, count and digest of that
order, the line's snapshot and changes, the old key, and the line it came from). `_send_give_back`
reads each again (`_places_now`: refused when its digest changed since the preview, or, cut off,
when it holds neither order), journals its order now (`PlaylistSnapshotStore`, migration 0161;
the `ENTRY_BACKUP`'s `playlists`), and after the history rebuilds it with Clear + AddFiles to
`_places_order` (the snapshot with the line's other changes, the restored entry's key at the old
places), then reads it back. `_undo_give_back` checks every playlist first (it must hold what the
give-back left, its journaled order, or a prefix of that order) and rebuilds the journaled order.
A given-back playlist line counts in `_given_back`, so a later restore never gives it back twice.

**A removal is carried once; a key alone never counts (bus 0109).** JRiver gives a path's
deleted key back on re-import, and a new library starts its keys again, so the real re-run in
a fresh library (key 50 again, the sandbox's journal holding older carries of "key 50")
planned no carry and a forget that would have deleted the copy's history. `_carried_removals`
now keys each standing removed-copy carry (applied, or left by an Undo; not given back) by its
removal receipt, the removed copy's server path (`source_path`) and the JRiver library it was
sent to (`library`, `JRiverClient.library`: the loaded library's name and path).
Only the same removal of the same path in the same library is never carried twice; a key
carried for another removal, path or library is carried again. Each carry line also keeps what
the removed copy's entry held (`source_now`).

**The forget never removes history that wasn't carried.** An old entry goes only when (a) a
carry line of its follow-up for it was applied (`carry_n`), (b) it holds no history and none of
the allowed own fields (`empty`), or (c) this removal's earlier carry (`carried`: same receipt,
path and library, still standing) moved exactly what it holds now (`_moved_exactly`). The
preview plans a `history_not_carried` or `changed_since_carry` report instead, and
`_send_forget` checks again (`_carried_exactly`). So an old entry the rules gave nothing from
(the kept copy's own rating wins, no plays) stays. Each preview records the library; a send
or an Undo with another library loaded is refused (`library_changed`), since its keys name
that library's entries. The playlist repair binds its confirmation and journals the same.

**One file read again, never a folder (bus 0117 to 0123).** On MC 34.0.71 (scratch library,
Update tags off and on) `Library/Import?Path=<folder>&Block=1` re-reads every entry JRiver lists
there; `Path=<one file>` reads only that file: its Rating always (empty when the file has none),
every field JRiver saves in tags where the file has that tag (a Comment the file lacks stays),
never plays or last played; it also adds a file JRiver doesn't list yet, and the folder's other
entries are untouched. So BeatNeat never imports a folder (`JRiverClient.import_file` refuses
one, and `import_folder` is gone). BeatNeat's write is the only reason a JRiver value may
change:

- **Planning** (`_plan`, `_want_import`, `_import_line`). Each change carries the tag fields its
  write set (`fields_set`, from the receipt's commit-time record, `media_fields_set`, through
  the injectable `fields_set` reader) and its writer kind. A file is read again only where its
  write set a field, or to list a file JRiver doesn't list yet (a created or moved-in file, an
  `import_and_carry` carry's new file, a kept copy, a restored copy JRiver no longer lists): one
  `import` line per file (`file`, `server_path`, `fields_set`, and for a listed entry its `key`
  and `now`, its Rating and every tag-saved field), planned after the changes' own lines (a
  `point` first) and before every carry. A rename or a managed restore sets nothing, so a
  listed file isn't read again. A change whose fields are unknown is a plain report line
  (`fields_unknown`, or `converted` for a conversion): no import, no put-back.
- **Send** (`_send_import`). The entry's Rating and tag-saved fields (`tag_fields`, read once per
  send) are read and compared with the preview (changed: refused), journaled (`ENTRY_BACKUP`),
  then the file is imported; each field the write didn't set (`_set_by_write`: its name maps
  to one of `media_fields_set`'s, or it has none and the write set no `other`) that JRiver now
  reads differently is put back: Rating with `set_fields`, a tag field with
  `put_back_tag_fields` (one `File/SetInfo` per field with `Dirty=0`), and read back. The
  `ENTRY_APPLIED` keeps `after` and the file's size and modification time. A tag field is put
  back only on a build in `VERIFIED_TAG_FIELD_BUILDS` (34.0.71, 2026-11-29, jrlib8): on another
  the line is refused with a plain reason and the file isn't read again. A new file is added
  with nothing to put back (and an entry JRiver's Auto-Import listed meanwhile is left to it).
- **Undo** (`_undo_import`) writes back exactly the values journaled before the import, only
  while the entry still holds `after` and the file is as the send found it; anything newer, in
  JRiver or in the file, and it is left alone and reported. With nothing to restore it is done,
  not counted. An entry JRiver added stays.
- **Values a put-back can carry** (bus 0124). Every JRiver call is a GET (MC 34.0.71: POST
  isn't usable). `JRiverClient._fits` is the only place the value rules live, and
  `can_put_back(key, field, value)` asks them for the call that would carry the field:
  - `set_fields` (Rating, history, the file name, the owner's own fields): one printable
    line, a history value without a comma or quote, the request URL (session token
    included) within the provider-wide `MAXIMUM_PROVIDER_URL_LENGTH` (2,048).
  - `put_back_tag_fields` (a tag field this session read): printable text that may hold
    line breaks (`MULTI_LINE_CONTROLS`: `\r` and `\n`; a tab or any other control
    character is refused), the URL within `PUT_BACK_URL_LIMIT` (16,384). MC 34.0.71 read
    `\r\n`, `\n` and UTF-8 values back exactly, and answered GET URLs up to 38,689
    characters (the evidence is in the constant's comment). Dropping back to 2,048 is the
    one line `PUT_BACK_URL_LIMIT: Final = MAXIMUM_PROVIDER_URL_LENGTH`.
  - Every value: text of at most 32,767 characters.

  The longer URL and the line breaks are asked for per call: `JRiverClient._send(...,
  put_back=True)` (only a `File/SetInfo` of a tag field this session read) passes
  `multi_line={"Value"}` and `maximum_url_length=PUT_BACK_URL_LIMIT` to
  `MediaServerRequester.send`, which refuses a URL past the limit in force before sending
  (`too_long`). In `providers/http.py`, `HttpRequest.maximum_url_length` is honoured only for
  a request to the transport's own configured server (its mirror); every other request, and
  every other provider, keeps 2,048. The entry's values are read exactly with `tag_values`
  (`File/GetInfo`, as many calls as keep each URL within 2,048; line breaks read back, a
  value with another control character is named unreadable). Where a field the write didn't
  set holds a value that can't be put back (or read back), the preview's line is a report
  (`put_back_unsafe`, naming the fields) and the send refuses it the same way just before the
  backup: nothing is imported. A long value the import wouldn't change is refused too (BeatNeat doesn't confirm what the file holds). A `ValueError` from a put-back is a failed
  line with a plain message and its journaled values (the read-back in `after`, which Undo
  uses), never out of the send or an Undo. `import_file` takes only a path whose suffix is an
  audio format BeatNeat knows.
- **Waiting** (bus 0122). A carry (or an import) whose file JRiver doesn't list yet is refused
  with reason `waiting` and its change goes back on the waiting list (`_wait_again`: a new
  follow-up with the same change, its recorded fields included, like `queue_removed_copies`), so
  it survives a restart and the next preview carries once JRiver lists the file.
- **What it replaced.** 0.8.64's folder-wide rating index (bus 0113: `_ratings_set`,
  `_plan_ratings`, `kept_for`) is gone: no other entry is touched any more, and the rewritten
  entry's own rating follows the rule above. The Undo of a `forget` imports the restored copy
  alone.

**Which library (bus 0110).** MC 34.0.71's `Library/List` has no path item: each library
has `Library{n}Name`, `Library{n}Loaded` and a description, `Library{n}`, such as
`'Main Library' is a local library located at C:\Users\…\Media Center 34\Library\`
(a DLNA one: `'<name>' is a DLNA library from a device on the network`). `library()`
takes the path only from exactly that local form with the same name, so the identity is
the name, a newline and the path, or the name alone. When another listed library has
the loaded one's name and the paths can't tell them apart (one has none, or they are
equal), sends and Undo are refused: "Two JRiver libraries are named X; rename one in
JRiver so BeatNeat can tell them apart." `_same_library` compares a line journaled
with the name alone by its name.

**A known alternative, not used: `Playlist/Build`.** On MC 34.0.71 (2026-11-29, scratch
library) `Playlist/Build?Keys=<k,…>&Playlist=<path>` replaced a static playlist's whole contents
in one call and kept its ID and the exact order, repeated keys included. It addresses the
playlist by **path** (a bare name hit the top-level playlist, `Group\Name` the nested one), and
JRiver took 6,000 keys in one 29,348-character URL, far past `MediaServerRequester`'s
2,048-character URL limit (`_MAXIMUM_PROVIDER_URL_LENGTH` in `providers/http.py`). BeatNeat
keeps `Playlist/Clear` + chunked `Playlist/AddFiles`, addressed by the playlist's ID, within that
limit.

**The repair** (`automation/jriver_playlist_operations.py`, `JRiverPlaylistRepair`) reuses Plex's
removal reader (`DuplicatePlaylistRepair.removals`, `_group_retained`, `_current_files`) and
`choose_playlist_target`. Its preview is stateless: every playlist line, and the removal scope,
is bound into `plan_digest(...)[:32]`. By default it checks only the removals whose journal
`sequence` is above the `removals_through` a finished repair recorded (every follow-up of that
repair `COMPLETED`, none undone; `last_repaired_through`), and skips the playlist reads when no
removal is in scope; `all_removals` checks every past removal again. The execute plans the same
scope as its preview. The execute re-plans, refuses any difference, journals the lines as
follow-ups of kind `playlist_repair` (ten playlists each, one `repair_id`) and sends them through
`JRiverFollowUp.send`; Continue finds the follow-ups by the confirmation. A waiting-changes preview
never plans a repair follow-up again, and the hourly retry never continues one. After a send, each
removed copy whose every place was repaired goes back on the waiting list
(`queue_removed_copies`, under `jriver_old_entries = remove` only), where `_carried_removals`
keeps the same removal from being carried twice and its forget goes only while the old entry
holds exactly what that carry moved.

| Operation | HTTP | MCP |
| --- | --- | --- |
| `media_servers.jriver.playlists.repair.preview` | `POST /v1/media-servers/jriver/playlists/repair/preview` | `media_servers_jriver_playlists_repair_preview` |
| `media_servers.jriver.playlists.repair.execute` | `POST /v1/media-servers/jriver/playlists/repair/execute` | `media_servers_jriver_playlists_repair_execute` (destructive) |
| `media_servers.jriver.playlists.repair.undo` | `POST /v1/media-servers/jriver/playlists/repair/undo` | `media_servers_jriver_playlists_repair_undo` (destructive) |
| `media_servers.jriver.playlists.journal` | `GET /v1/media-servers/jriver/playlists/journal` | `media_servers_jriver_playlists_journal` |

**A playlist copied to JRiver (0.9.12).** `application/playlist_jriver_copies.py` (`JRiverCopies`)
fills one static playlist through the same follow-up journal, with the kind `playlist_copy`.

- **BeatNeat creates no playlist.** No call for it is verified, so the person makes an empty one. The
  copy finds it by its name. A Smartlist, a group or two playlists with that name are refused.
- **Whose copy it is:** a playlist that holds songs is filled again only when it holds what the last
  copy of the same source playlist left there. The playlist repair of BeatNeat itself doesn't count
  as somebody else's change.
- **The songs** are looked up by their path as JRiver sees it. Each one that JRiver doesn't list, or
  lists twice, is named in `left_out`.
- **After a stop,** the line has its backup and no end. `library.playlists.arrange.resolve` takes
  `continue` or `put_back`. The sender of waiting changes leaves such a copy alone.

**Nightly renewal (0.9.12).** `application/playlist_nightly_copies.py` finds the copies in the
journals of the playlist files and of JRiver. The choices, the last results and the tries of the night
are one JSON row in `app_settings`, with the key `playlist-copies`.
`automation/playlist_nightly_operations.tick` looks every two minutes and starts
`library.playlists.copies.renew` once the overnight window has begun. A renewal is an ordinary preview
and write, with `replace` only for BeatNeat's own unchanged copy.

- **No copy gets shorter by mistake.** `_Look` sees each copy as it would be written. If the copy
  would lose a song while another one isn't found, the whole copy stays. After a Rename the two
  programs learn of the new file name at different times, and nobody can tell which song it is.
- **Songs that Plex took out.** After a Rename, a conversion or a duplicate removal, Plex drops the
  old file from its playlists until BeatNeat puts the new one there. While a note about that is open
  for the playlist's number (`application/plex_playlist_waits.py`), a renewal reads nothing. It looks
  again under the playlist writer lock after the final read. A deleted song without another file
  in its place holds nothing up. The
  notes don't name their server, so one from another server with the same number counts too.
- **After 7 days** the reason is `song_overdue`, and `PlexPlaylistOperations.recovery_rows` offers
  `leave` for overdue entries of one playlist captured in the same batch. Notes without a batch
  stay separate. Confirmation checks the tick and every journal head again under the writer lock.
- **A choice that can't be read** counts as not ticked and takes no other one with it. `lost` in the
  row stays until the person chooses again.
- **What the last look found** is one row for each copy in `provider_cache_entries`, with the provider
  `playlist-copies` (`application/playlist_copy_memory.py`). It has JRiver's entry for each place, or
  why a song stayed behind. JRiver is only asked for the places that changed, and for all of them once
  a week or when the mapped folders or the library change. A lost row costs one full look.
- **The same playlist:** Plex's number can belong to another playlist on another server. So the row
  also keeps Plex's `guid` of the playlist, or the server's own ID with the playlist's name.
  If the other playlist has the same songs, there is nothing to write, and the row takes that one.
- **An Undo in JRiver** first looks for every old song, one search for each album folder or song, with
  progress and Cancel. Only then it takes the right to write.
- **The list of copies** reads one line of the journal for each playlist
  (`MediaServerFollowUpJournal.playlist_heads`), not the stored lists of songs.

**A playlist BeatNeat emptied (0.9.9).** A rebuild is `Playlist/Clear` and then
`Playlist/AddFiles`, so a stop between the two leaves the playlist short. The journal tells it from
an edit in JRiver: the line has its backup (`ENTRY_BACKUP`) and no end, and the playlist still
holds nothing, or only the first part of the order BeatNeat was adding. Such a playlist counts as
BeatNeat's own change. Continue and Undo both rebuild it, and neither a repair, a give-back nor
an Undo closes its follow-up while one is still short: the run pauses itself with
`jriver_playlist_short`. In the journal the playlist's `state` is `cut_off`, `undo` says whether
Undo puts it back, and the repair's `continue` holds the confirmation to go on with (`null` when
there is nothing to continue). The Undo's result lists such playlists in `unfinished`. A second
Undo of a repair answers `already_undone`.

A new change never plans a playlist that an earlier one left unfinished: it would keep the short
list as the old order. `JRiverFollowUp.unfinished_playlists` reads them from the journal (a backup
without an end, or an Undo's rebuild mark without one). The repair's preview names them in
`unfinished_playlists`, and a waiting change reports them with `playlist_unfinished`. A repair that
was cancelled doesn't count as finished, so the next check looks at the same removals again. In the
repair journal such a playlist has `short`, and `media_servers.waiting` names them all in
`unfinished_playlists`, so the Overview never says that nothing waits.

**Another address (0.9.9).** The journal's scope is the server's address, but a short playlist is
looked for under every address. The playlist's id and name, or the files that the journal names, say
whether it is this one: a doubt holds new repairs of it. Continue and Undo ask for more, because they
write: the playlist's id and name, and a file under the key that the journal has. The library's name
and path prove nothing here, because two computers with the same Windows account name have the same
ones. Without that proof Continue answers `library_changed` and Undo is refused, with the way out:
nothing is journaled, so back at the former address the playlist is still named and can be filled.
Only a repair that is short crosses over (`former_address` in the journal). An event with the new `address` marks that it went on or was undone there, so its
Undo stays available under that address too. The hourly retry never goes on under another address,
and everything else stays with its own.

**What Home shows (0.9.9).** `JRiverFollowUp.saving_state` stands around each repair and Undo:
`JRiverOperations` saves `waiting` before the first write, so it stays true when BeatNeat is killed,
and what is left at the end (`save_left`), also after an error. A Cancel does the same in its run's
transaction (`discard_send`). `items` and `unfinished_playlists` both count: `clear` is never saved
while one of them is there, and the hourly retry ends a `waiting` that nothing stands for.

**What the preview left open.** Check `unreadable_playlists` and `counts.removals_not_mapped`
for playlists that could not be read and removed copies outside JRiver's mappings.

Long repairs keep all positions under one confirmation. The journal writes a large preview
in consecutive PREVIEWED events in one transaction. The last event binds the complete
document by digest. The reader checks the digest before returning the preview. Snapshot
rows hold up to 200,000 keys each. Further rows are bound to the first snapshot ID, the
whole order digest and the part number. Each row and the combined order are checked.

The execute is a run (`media_server_send` hooks: Pause, Continue, Cancel; the discard hook keeps
Undo for what was sent). The desktop route is `ui/jriver_playlists_tool.py` (Tools > Media
servers > JRiver > Playlist places).

**Is an entry still listed?** On MC 34.0.71 `File/GetInfo` still answers for a key
`File/Delete` removed (with its file name and media type), while `Files/Search` no longer
lists it and the library count drops. So whether an entry is in the library is always a
search by its file name (`_listed`, `entry_by_path`): the forget's checks and read-back, a
carry's and its Undo's kept entry, the forget's Undo and a playlist Undo's touched entries
(each playlist line keeps the removed copies' paths, `paths`). `File/GetInfo` only reads
the values of an entry a search found. The fake answers `File/GetInfo` for a removed entry
too (`removed_entries`).

**Verified builds.** `JRiverSupport.entry_deletes` and `.playlist_edits` are true only for a
build in `VERIFIED_DELETE_BUILDS` and `VERIFIED_PLAYLIST_EDIT_BUILDS`; on any other build the
planner reports the step as waiting and `delete_entry` / `rebuild_playlist` refuse whatever the
caller asks. A build enters a set only after a real-install check on test data for that exact
build, with an evidence comment (date, scratch library, what was observed).
`VERIFIED_DELETE_BUILDS` holds MC 34.0.71 (2026-11-29: the library entry only, both for a file
already moved away and for one still on disk; no file changed, the Recycle Bin count unchanged).
`VERIFIED_PLAYLIST_EDIT_BUILDS` holds MC 34.0.71 too (2026-11-29: Clear + AddFiles in 7 chunks
kept the exact order with a key twice and a key three times, a 40-key reversed rebuild and the
restore matched, and the playlist kept its ID through the Clear; no file changed). The same
check confirmed the Serialize form (`2;<count>;-1;<keys…>`, `2;0;-1` for an empty playlist,
duplicates kept) and the `Playlists/List` fields (`ID`, `Name`, `Path`, `Type`) and types
(`Playlist`, `Smartlist`, `Group`).

**The fake** (`tests/fake_mcws.py`) records `would_delete_file` for a `Mode` other than absent
or empty, `deleted_entry_of_present_file` for a delete whose file is on its disk, and
`smartlist_touched` for any `Playlist/...` call on a Smartlist or group, and answers each as a
failure. A deleted entry leaves every static playlist (the pessimistic reading). Its files
hold tags (`tag_file`), and `Library/Import` reads them again as the probe showed: one file
alone (added when not listed), Rating always, a tag-saved field where the file has it;
a put-back of a tag field is allowed only while `tag_field_writes_verified`.

## Kodi (0.8.63, phase 1)

Kodi has no call that changes a song's file: at its next scan a moved file is a new song, and
history survives only an unchanged full path. So the follow-up scans the changed folders itself
and carries each moved song's history to its new song. Every change has an exact preview, a
verified backup and Undo, and the client never sends a tag field or anything that deletes a
file.

| Module | Role |
| --- | --- |
| `providers/media_server_kodi.py` | The JSON-RPC client (POST `/jsonrpc`, HTTP Basic on every request, 64 KiB request limit): only the methods in `METHODS`, through `MediaServerRequester`. `SetSongDetails` takes `userrating`, `rating`, `playcount` and `lastplayed` only. |
| `application/kodi_follow_up.py` | The follow-up for every device: waiting, exact preview (the old song's history journaled before any scan), the shared-library guard, send with scans and the verified backup, Continue and Undo. |
| `application/kodi_library.py` | The Test, the read-only Check, the history copy, the Clean on request and a folder's cover refresh. |
| `automation/kodi_operations.py` | Kodi's operations and its health record for Home. |
| `automation/media_server_programs.py` | The shared waiting, preview, send, Undo and history copy over JRiver and Kodi: one confirmation for both. |
| `ui/kodi_settings.py` | The Kodi rows in Settings. |
| `ui/media_servers_page.py` | Tools > Media servers: the tabs, their tasks and the overview. |
| `ui/kodi_library_tool.py` | The tasks Clean library and Cached pictures. |
| `application/album_cover_plan.py` | Finds one shared cover name, checks the mapped album and binds the selected track and saved picture to the destination. |
| `automation/album_cover_operations.py`, `application/album_cover_transactions.py` | Share the local check, exact replacement preview and receipt with `ui/kodi_album_cover_tool.py`. |
| `application/kodi_album_scan.py` | Binds a separate folder scan to verified receipts for new album pictures on one device. |
| `application/kodi_playlist_repair.py` | Resolves a missing mapped entry only from unique inventory path history. For a reused path it checks both files and warns only if the playlist's modification time predates the earlier song's last departure. A warning never proposes a replacement. The existing playlist transaction owns the write and Undo. |

The local check uses `AlbumCoverCheck`. It lists regular files and reuses the scanned
album tags only while their sizes and modification times match. Missing or stale tags
hold the folder for a rescan. The check validates the picture bytes without opening
the songs. It can stop during discovery or between mapped folders. A preview repeats
the checks and hashes the entire source track to build a serializable `AlbumCoverPlan`.

The album picture workflow uses `ReviewedSidecarTransactions` with its own journal,
`album_cover_file_events`. Each receipt identifies one file. The writer rebuilds the saved
choice and folder evidence before intent and again before publication. A replacement
backs up the exact old bytes and stages the new JPEG. Recovery checks the journal,
stage, target and backup before settling an interrupted write. If a different file now
occupies the path, the receipt stays visible in Activity for recovery.

For a selection, `automation/album_cover_group_operations.py` checks aggregate recovery
space and `db/album_cover_groups.py` records the group with its child previews in a
single transaction. Each member references the immutable file event, including the
entire plan, by sequence. The insert guards check order, distinct folders and the
current receipt before accepting a claim. An individual Save cannot consume a
reserved preview. The existing transaction runner records each intent and outcome.

Activity reads all child heads of each visible selection, including after an
interruption. The Undo preview checks the published identities and returns reasons
for omitted files. It binds the remaining exact heads in reverse order. Only the
fresh confirmation can start this Undo. Each file retains its individual Undo.
Startup reconciles pending child intents without resubmitting the selection.

The album check reads directory entries to distinguish exact spellings on Windows.
Version 2 plans cover a new `cover.jpg` beside ignored `FOLDER.JPG` and a reviewed
replacement of `thumb.jpg`. Neither operation changes an existing spelling.
All other plans retain version 1. The preview binds the ignored names to the
mapping digest. The scan preview and its confirmation rebuild this digest from
the directory entries and current mapping before contacting Kodi. Earlier receipts
keep their exact target for recovery and Undo.

The [artist gallery](../user-guide/review-and-apply.md#artist-images) offers a Kodi
destination for an enabled mapping that resolves back to the same `artist.jpg`.
The folder plan records a mapping digest for Kodi only. Older plans retain their
original encoding. Kodi and Navidrome can read the same JPEG, so both destinations
contribute changes to the Navidrome scan queue when mapped.

Folder artwork rereads the directory. Review's companion planner reads the current file
identity, and local artwork discovery still requires an album-identifying directory.
A picture change does not alter the audio size or modification time that the scanner uses
to detect an outside edit. Changing an audio file still triggers that check.

### Methods and fields

Checked against Kodi's `methods.json` and `types.json` at the 21.3-Omega tag (interface 13.5.0)
and the kodi.wiki pages for interface 12 (Kodi 19) and 13 (Kodi 20); `version.txt` reads 12.4.0
(19.5-Matrix), 13.0.0 (20.5-Nexus), 13.5.0 (21.3-Omega) and 13.2000.0 (22.0rc2-Piers).

| Method | Parameters used | Why |
| --- | --- | --- |
| `JSONRPC.Version` | none | The interface version (`major`, `minor`, `patch`); the tested range is 12 and 13. |
| `Application.GetProperties` | `properties: ["name", "version"]` | The program's version for people. |
| `AudioLibrary.GetSongs` | `properties`, `limits` (`start`, `end`), `filter` (`path`/`filename` with `is`), `sort` (`dateadded`) | Pages of 2,500 songs (halved when an answer passes 1 MB), one folder, one file. `is` is SQL `LIKE`, so each match is checked exactly. |
| `AudioLibrary.GetSongDetails` | `songid`, `properties` (`file`, `userrating`, `rating`, `playcount`, `lastplayed`, `art`) | Read a song back; a gone id answers `-32602`. |
| `AudioLibrary.SetSongDetails` | `songid`, `userrating`, `rating`, `playcount`, `lastplayed` (`YYYY-MM-DD HH:MM:SS`) | The carry and its Undo. |
| `AudioLibrary.Scan` | `directory`, `showdialogs: false` | One folder at a time, only while Kodi is idle. |
| `AudioLibrary.Clean` | `showdialogs: false` | Only the Clean on request. |
| `XBMC.GetInfoBooleans` | `booleans: ["Library.IsScanningMusic"]` | Wait before and after each scan and the Clean. |
| `AudioLibrary.GetProperties` | `librarylastupdated`, `songslastadded`, `songsmodified` | The shared-library fingerprint. |
| `AudioLibrary.GetSources` | `properties: ["file", "paths"]` | Each source's `sourceid` and folders, for the Check and the Clean's checks. |
| `Files.GetDirectory` | `directory`, `media: "music"`, `limits` | Whether Kodi lists a source folder (`list_state`: `listed` or `cant_tell`; Kodi 22 refuses every file-system path), and each source's own library address, `musicdb://sources/<id>/`. |
| `Settings.GetSettingValue` | `musiclibrary.updateonstartup`, `services.esallinterfaces` | The Check's two settings. |
| `Textures.GetTextures` | `properties: ["url", "cachedurl"]`, `filter` (`url` with `is`) | The cached pictures of a song's `art` (`thumb`, `album.thumb`) or a folder image. |
| `Textures.RemoveTexture` | `textureid` | The cover-cache refresh. |

**The version gate.** `support_for` looks at the interface major only: 12 and 13 are tested,
older is read only, newer is read and its changes wait. It doesn't look at the program's
version or whether it is a release candidate (Kodi 22.0 RC2 reports 13.2000.0 and is treated
as tested); whether it should is for a later round.

### Lines and the journal

A Kodi follow-up holds at most 20 changes. Its lines are `scan` (a folder, `role` new or old),
`carry` (the new song's path, the old song's id and journaled `source` history, `now` and `new`),
`cover` (an image address and its cached pictures) and `report`. The journal is the shared one
(migration `0150_media_server_follow_up`, which already takes `kodi`); a carry's `ENTRY_BACKUP`
holds the new song's values just before the change. Clean, a cover refresh for a replacement,
and a folder scan for new album pictures have their own `kind` (`clean`, `covers` or
`album_cover_scan`) outside the waiting list. A local save never contacts Kodi. The scan
preview checks the saved pictures against their receipts and journals all batches under
one confirmation. The send checks the same device, mappings, pictures and folders before
connecting. It uses the normal idle check, serial scan and per-line completion records.

### The shared-library guard

`KodiFollowUp.shared_library` compares each enabled device's fingerprint: song count, the newest
song's id and file, and the library's last update, last addition and last change. A device whose
fingerprint equals an earlier one's gets `report` lines (`reason` `shared`) except its `cover`
lines; a device whose earlier devices can't be read waits.

### Seams

- **Connection Test**: JRiver and Kodi use their own read-only Test in Settings. It shows the
  certificate for owner approval before an authenticated request to a new self-signed server.
- **The job controls**: Kodi's long jobs use the run specs of `automation/runs.py` (`items` hooks:
  `is_cancelled` and `progress`; the history copy's `checkpoint`). Both engines list
  entry-step heads and use the same Undo processing. The shared send's discard hook retires
  remaining lines under the original confirmation in the transaction that cancels the run.
  A read-back backup stays available when a reply was lost, and each engine checks the mapped
  file and its state before restoring it.

## Kodi phase 2 (0.8.64): playlist files

Kodi's JSON-RPC edits only play queues (`Playlist.*`), never saved playlists, and Kodi 22
refuses `Files.*` on file-system paths. So Kodi's saved music playlists, the `.m3u` files in its
userdata `playlists/music` folder, are edited as files, by the same machinery as the library's
own playlist files (**Update playlist files when BeatNeat moves or removes files**). No
Kodi request is involved.

| Module | Role |
| --- | --- |
| `application/kodi_playlists.py` | `KodiPlaylistForm` (Kodi's path form for one device), the devices' playlist folders (`kodi_playlist_sources`, `list_kodi_playlist_folder`), the smart-playlist rules and notes, and the Check's `playlist_folder_check`. |
| `domain/playlist_files.py` | `rewrite_playlist`, `playlist_entry_source_key` and `playlist_entry_matches_change` take an optional `EntryForm`. Without one they read this computer's paths, as before. |
| `application/playlist_file_updates.py` | `PlaylistEdit.kodi`, its journal key and its `source_key`, `matches_change` and `rewrite`; the Kodi pass of the review; `require_playlist_roots` for a Kodi playlist; `PlaylistReview.notes`. |
| `application/playlist_index.py` | `PlaylistSearch.kodi`: the enabled devices' folders, from the settings the search is built with. |

**The setting.** `KodiConnection.playlist_folder` is per device, beside its mappings: blank (the
default) or a safe absolute folder on this computer, read lexically
(`media_server_settings.kodi_playlist_folder`). The devices are machine-local, so profiles never
carry it.

**Which playlists.** `PlaylistSearch.kodi` holds each enabled device with mapped folders, in
Settings order. A review takes a device when a changed source is in one of its mapped folders.
It lists that device's folder once, without the index (the folder is outside the library) and
without following a link, and reads its `.m3u` and `.m3u8` files with the same bounded, exact
reads, in the same read budget. A folder two devices share is read with the first one's form.
A Kodi folder inside a library folder is read once, in Kodi's form.

**Kodi's path form.** `KodiPlaylistForm` carries the device's label and all its mappings. An
entry becomes a local path through `local_path_for_server`, so an `smb://`, `nfs://`, drive,
UNC or POSIX entry is read exactly as the follow-up reads Kodi's song paths. `spell` writes a
target in the entry's own form: the entry's prefix as spelled when its mapping still covers the
target (otherwise the target's mapping's server root), the entry's separator, and the entry's
spelling of the leading folders the change leaves alone. The result must read back to the
target exactly, or the playlist is a problem. `domain/playlist_files` keeps every other byte:
encoding, BOM, line endings and the `#EXTCPlayListM3U::M3U` and `#EXTINF` lines.

**Unsupported entries.** An entry whose address has an authority with `@`
(`smb://user:pass@…`) never matches and is never journaled (`PlaylistEdit` refuses one). In a
preview it is a problem when, without its credentials, it maps to a changed file or has a
changed file's name; the reason never holds the entry. A playlist that holds such an entry
anywhere is never edited (`EntryForm.refusal`): its backup would copy the password into the
recovery folder. An entry that does not map is a problem only when its file name is a
changed file's.

**The journal.** A Kodi edit's document has one more key, `kodi` (`device` and `mappings`), and
an edit without it is read as before, so earlier journals load unchanged. Each check that a
journaled entry belongs to its change (the Review manifest, the rename plan, the removal and
conversion evidence) asks the edit, in its form. Backups, stages, Undo, restore and startup
recovery need nothing new: they bind the playlist's bytes. Before a write and an Undo,
`require_playlist_roots` checks that a Kodi playlist is still directly in a device's
`playlist_folder` (not in a saved library folder, which a Kodi edit never needs).

Before either rename in a Kodi playlist repair or its Undo, the server records the exact
playlist and receipt member in `kodi_playlist_recovery`. A new edit of that path waits for
the interrupted change to settle, even after the folder returns. Other playlists in the
same folder remain available. Startup and **Try again now** check the receipt and copies
before restoring a missing playlist. An M3U file can also be the output of a playlist
rule. The writer checks that journal by target before allowing a different operation
to edit the same file.

**Notes.** `PlaylistReview.notes` are plain lines that need no confirmation: a device whose
folder is blank, can't be reached (`unreachable` only for the errors that say so), may not be
read or can't be listed, and each smart playlist below. Every preview with `playlist_problems`
has `playlist_notes`; `playlist_exception_preview_fields` adds them and leaves them out of the
exception's confirmation id, and the desktop confirmations show them as plain lines. Full Auto
holds a path change that a Kodi playlist names, as it does for a library playlist.

**Smart playlists.** `.xsp` files are read, never written: `smart_playlist_rules` parses them
with a parser that refuses a document type and keeps the `path` and `filename` rules, values
from `<value>` elements or the rule's own text. A note names each smart playlist one of whose
rules names a moved file's Kodi path or file name differently after the change (any operator,
case and separators aside). A removal without a kept copy is not reported: the file drops out
by itself.

**The Check.** `playlist_folder_check` lists the folder once and reports `state` (`not_set`,
`reachable`, `unreachable`, `refused`, `unknown`, `not_folder`, `link` or `too_many`), the
counts and a message. Kodi's Check adds it as `playlist_folder`, a note when the folder is blank
or listed and a warning otherwise, and also when Kodi does not answer.

**Not done.** Entries in Kodi's `special://` form and relative entries are not read (Kodi writes
absolute paths); a playlist folder's subfolders are not read; smart playlists are never edited.

## Kodi phase 2 (0.8.64): Kodi 22's Check and Clean

**The finding.** Kodi 22.0 RC2 (interface 13.2000.0, the real install on 2026-11-29) answers
`Files.GetDirectory` and `Files.GetFileDetails` with `-32602` for every file-system path, its
own music sources and `special://` included; only its library's own addresses answer
(`musicdb://sources/`, `addons://`). The evidence is `FOLDERS_REFUSED_EVIDENCE` in
`providers/media_server_kodi.py`. Phase 1 took a refusal as "Kodi can't reach it", so Kodi
22's Check called every source unreachable and its Clean was always refused.

**Can't tell, never unreachable.** `KodiClient.list_state` answers `listed` or `cant_tell` (any
refusal but a refused password); `can_list` is `list_state == "listed"`.
`KodiClient.music_sources` gives each source's `sourceid`, label and folders, and
`KodiSource.library_address` its `musicdb://sources/<id>/`.

**What this computer sees decides.** `kodi_library._SourceTally` counts each source folder's
songs and how many are on disk, from the songs the Check or the Clean reads anyway (no extra
request), and `rows` names each folder's `here`: `reachable`, `unmapped` (no mapping covers
it), `not_reachable` (its folder isn't there from this computer), `no_songs_on_disk` (it has
songs and none is on disk: an empty mount, say) or `few_songs_on_disk` (0.9.9). The last three
look missing. The Check adds what
Kodi said of the folder (`kodi`) and of the source's library address (`library`), a note when
Kodi refused to list its folders, a warning for each missing source and a note when the
library address didn't answer. The Clean is refused while a mapping's local folder isn't
there, while a source looks missing, while a source with songs has a library address that
doesn't answer (bus 0124: Kodi's own library no longer knows it; on the real Kodi 22.0 RC2
it answers), or while Kodi lists songs outside the mappings; a folder Kodi won't list no
longer refuses it. The Check's `sources.unknown_to_library` names such sources.

**A share that is off (0.9.9).** An empty mount point passes for a folder, and a source can name
the same share in another way than the mapping (`smb://NAS.local/Music`, `smb://nas/music/`). So
the songs are tallied for each mapping as well as for each source, and folders are compared without
case, the server's domain, a user name, a port or a last slash. A mapping
or a source looks missing when none of its songs is on disk, or when more than half **and** at
least 20 (`_FEW_LEFT`) are gone. A person removes albums and keeps most of a folder; a share that
is off takes everything but a few leftovers. Below 20 songs the list is short enough to read. The
Clean checks the same just before it is sent.

**One of two drives off (0.9.9).** The tally of a mapping or a source can't see one drive below it
that is off: the songs of the other are still there. So folders below a mapped one are tallied too,
at any depth, and the topmost with at least `_FEW_LEFT` songs and none on disk is a gone folder. It
was deleted, or its drive is off; BeatNeat doesn't guess. The preview lists them in `gone_folders`
(`folder`, `songs`; the largest first), and `media_servers.kodi.clean` takes exactly those names as
`deleted_folders`. Any other list is refused with `reason: "confirm_folders"`. The names are bound
to the preview by a digest, and the check before sending must find the same folders. The folders
with fewer songs are counted in `small_folders` (`count`, `songs`, and `folders`: all of them with
`every_song`, else the first 100); the message gives their sum, and says that every mapped folder is
reachable only when no folder is gone.

**There, gone or not known (0.9.9).** `kodi_follow_up.look_at` has three answers: the file or
folder is there, it is clearly gone (Windows errors 2 and 3, `ENOENT`), or nobody knows (it raises:
access denied, an I/O error, a timeout, a network name that isn't found, a path that is too long).
The preview and the last look both use it. A song that isn't known is never listed for the Clean:
the Clean is refused, and `reasons` names the folders with their songs and the error. The Check
counts such songs in `files_not_read`, not in `files_gone`.

**The last look (0.9.9).** Kodi ignores a Clean during a scan, so BeatNeat waits up to ten minutes
for one. Right after that wait and right before the request, `_last_look` compares the mapped
folders, the gone folders and the missing songs with the preview. Any difference sends nothing: the
result is `refused`, the entry is closed as refused, and the preview is used up. The look lists each
folder once and never asks for a single file, and it reads Kodi's song list in pages of 2,500.
Measured on this computer's side: 0.3 s for 19,000 songs in 1,900 local folders, and 15 s for
190,000 songs in 19,000 folders at 5 ms a folder (about 48 s at 20 ms), plus Kodi's 76 pages.

**Every song by name (0.9.9).** `media_servers.kodi.clean.preview` takes `every_song`: a change
without Undo is confirmed by name, so the window asks for it and `lines` then has every song and
`more` is 0. Without it, `lines` has the first 100 songs and `more` counts the rest, whichever
interface asks. A stopped preview answers `stopped` and leaves an earlier one as it was. The Clean
itself compares a digest of every song. Above 500 songs (`_ASK_EACH_SONG`) the check after the
Clean reads Kodi's whole song list, so its numbers hold for any size.

**While the background server writes (0.9.9).** The previews of the Clean and of the cached pictures
keep the list that is sent later, so they run where the change will run (`audit_uses_writer`).
`ToolServerService` sends them, and the previews of both playlist repairs, as runs with progress;
the page's Stop cancels such a run, never pauses it, because a stopped check starts over. The Clean,
the cover refresh and JRiver's repair are submitted there as jobs; both playlist Undos are followed
as runs. When neither this window nor the server can write, the page asks about it at the click.

**What wasn't looked at (0.9.9).** `media_servers.kodi.covers.preview` lists the pictures of the
devices it could read and names the rest in `not_checked`, each with `device`, `reason` and
`message`: `not_answering`, `credential_rejected`, `version_not_tested`, `not_configured` or
`not_mapped`. Without a device, `folder_unread` says that the folder can't be read here and
`too_many_files` that only the first `limit` of `count` files were looked at. The status is
`not_answering` when every device is off or refuses, `not_checked` when none could be read for
other reasons, and `nothing_cached` with another headline when something was left out. The refresh
goes on with the other devices when one goes off. The other checks count the same way:
`not_mapped` (album covers), `unread_playlists` and `unlisted_problems` (playlists), `listed`
(a refused Clean) and `in_other_folders` (a refresh of one folder).

**What a check left open on the page (0.9.9).** `ServerTask.ended` gives these numbers to
`AuditOutcome.unread` and `unsolved`, and `nothing_found` shows a task's clear heading only when
both are 0. `tests/ui/test_v099h_honest_end.py` is the table of every way an item goes unchecked,
for every task and scope. `application/server_checks.py` keeps one saved check per task and folds
them into one for the Tools list. A task that wasn't checked for a server that is on counts there
as `unread` and is named. A check of one device never answers for another, Cached pictures (one
folder) never counts for the Library, and a refresh of one write or folder is saved apart
(`media_servers_refresh_part`). A check is dropped once a job of its task used it, or once it is
older than the time jobs are kept. Which servers a check was for is saved beside it by
`save_check_servers` (the setting `media-server-check-servers-v1`, keys made from the addresses). A
new or replaced server isn't among them, so it isn't checked yet; a check without that note proves
nothing for any server.

**Each Kodi has its own answer (0.9.9).** `media-server-health/kodi.json` keeps the last answer of
each device in `devices`. `KodiFollowUp.take_answers` gives what the devices that a job asked have
answered; the others keep theirs. `read_media_server_health` has one line for all of them (Home, and
the refresh) with the worst state: a problem first, then a device that nobody asked, and it names
which. With `each_device` (the Overview) every device has a line. A job that fails after its devices
answered puts its problem on the devices it asked. The Overview counts a server without a saved
answer as `never_checked` and one that didn't answer the last time as `unreachable`; both are
`unread`.

**What it can't prevent.** A share only Kodi can't reach (this computer sees its files) isn't
stale in the preview, and Kodi 22 can't say so, so Kodi's Clean may still remove its songs. The
Clean journals the count of songs Kodi listed (`listed`) and, after Kodi is idle again, counts
the songs it still lists: songs removed beyond the preview's are `beyond_preview` in the
result, `beyond` in the journal's last line, and make the run `partial`.

**Names.** `KodiConnection.label` is the device's own name, or "Kodi" without one (0.8.63
read "Kodi (Living room)"), and `possessive` its possessive, in every message: the Check,
the Clean, the follow-up and the playlist notes. A Kodi playlist edit journals the label;
`kodi_device_name` and `kodi_possessive` read 0.8.63's "Kodi (Living room)" as "Living
room".

## Kodi phase 2 (0.8.64): removed duplicate copies

The rules are JRiver's phase 2 (above), in Kodi's terms, in `application/kodi_follow_up.py`.

**Waiting.** `KodiFollowUp.queue` turns a receipt's deleted file that a duplicate removal
took away into a `removed_copy` change and a created file a Duplicates restore brought back
into a `restored_copy` change (`_copy_change`, reading the removal and restore journals
through `jriver_follow_up.duplicate_removal` and `duplicate_restore`; tests inject
`removal` and `restore`). No request is sent, so Duplicates never waits for Kodi. The
receiver is `duplicate_copies_user_data_target`'s copy; `KodiSettings` carries
`carry_user_data`, `user_data_target`, `copy_rating_policy` and `copy_play_policy`.

**The carry** (`_plan_removed_copy`) is a `carry` line with `removed_copy`, `operation_id`,
`rating_policy` and `play_policy`; `line_carry` and `carry_values` compute it under the
line's policies (a rename's line has none: prefer kept, add plays). Its source is the
removed copy's song, or the daily copy when Kodi has no song for it. When Kodi doesn't
list the kept copy, a `scan` of its folder goes first; when the send still finds no song,
`_wait_again` starts a new follow-up with the same change and the journaled `source`, so
the next preview plans it again even if the scan dropped the old song. The same removal
is never carried twice (`_sent_carry`: a standing carry of that receipt and file, not
given back). The old song stays: a reported line, `copy_song_stays`, or
`copy_song_scanned` when the scan that lists the kept copy drops it too.

**The give-back** (`_plan_restored_copy`, `_send_give_back`) follows a `scan` of the
restored copy's folder. `give_back_values` gives back exactly what the carry moved,
comparing the kept song's values before and after the carry (its `ENTRY_BACKUP` and
`ENTRY_APPLIED`) with now: plays come off by the carried amount; a rating or last played
goes back only while it holds the carried value; Kodi 22 can't clear `lastplayed`, so a
kept copy that had none keeps the carried time (`not_reversed`). When Kodi no longer
lists the restored copy's song, or lists it with no history, `old_values` puts its
history back on it; when its song holds something else, the kept copy keeps the fields
it no longer holds. The backup holds both songs (`old`), and Undo restores each while it
holds what the give-back left.

**Undo of a removed copy's carry** is left alone while Kodi no longer lists the removed
copy's song and the copy is not back on disk (`_history_safe`). A device sharing an
earlier device's library gets `shared` reports; the first device sends.

**One song for two files.** Kodi 22.0 RC2 on the real install kept one song for two files
with the same tags: a scan of a byte-for-byte copy's folder moved the song (its id) to the
copy, and a scan of the original folder after the copy went moved it back; whichever folder
Kodi scanned last owns it (most likely its match on album, disc, track and title). Each
move **cleared the song's rating, plays and last played**. So every carry, a rename's and a
removed copy's, records the source song's id (`source_songid`: the old song's, or the daily
copy entry's `entry_key`). At the preview, a receiving song with that id that still holds
at least the source's plays (`is_same_song`; a new song that gets a deleted song's id holds
none) is a `same_song` report. At the send, a receiving song with that id is one song: it
gets nothing when it still holds its history (`same_song`), and exactly its own history,
never the policy's carry, when Kodi's move cleared it (`same_song`, `kodi_cleared`, with
the backup of the cleared values); Undo of such a line restores nothing (it would clear
the song again), and `_sent_carry` skips it. `_same_song_removal` finds either for a
restore, and `_tags_match_kept` compares the restored copy's tags with the kept copy's as
BeatNeat's inventory reads them (`inventory_tags`); either way the restore gets a
`same_song_restored` report and no scan of its folder (the scan would move Kodi's one song
away from the kept copy and clear it). Tags BeatNeat can't read are no match, and the
folder is scanned as before. A give-back that finds the kept path unlisted and the
restored path holding the kept song's id (planned, or after its own scan) gives nothing
back. The fake moves a song the same way, clearing it: a scanned file with no song of its
own takes over the song with its tags (`FakeLibrary.tag`).

**The journal walks.** `_sent_carry`, `_given_back` and `_same_song_removal` read the
device's waiting-change follow-ups only (`_own_carries`: not cancelled, not the Clean's or a
cover refresh's) and only their numbered lines (`_numbered`): the Clean's song lines have no
`n`, and a restore whose lookback held a Clean failed its preview on the real install.

**A scan Kodi skips.** On the real Kodi 22.0 RC2 a requested scan of an existing folder was
skipped ("does not exist - skipping scan") after an earlier scan of it had run late, when the
folder was gone; a scan of the parent found the file at once. So when a carry's (or a
give-back's restored copy's) folder was scanned and Kodi still doesn't list the file,
`_find_after_parent_scan` scans the folder's parent once, only strictly inside the mapping's
server folder (never the mapped folder itself, the whole library), and looks again; after
that the change waits as before. The parent is never scanned when one of its other folders
holds a file whose album, disc, track and title another file BeatNeat knows shares
(`inventory_duplicates_near`): Kodi's scan would move that song there and clear it. The
change then waits, and its line suggests Kodi's own library update or a scan of the folder
in Kodi (`DUPLICATES_NEAR_MESSAGE`). The fake's `skip_scans` skips such scans, and its scans
are recursive, as Kodi's are.

**Last played stamped.** Kodi 22 sets today's date as `lastplayed` when a song with none gets
a `playcount` above 0 (a song that has one keeps it through any play count). A carry or a
put-back whose source has plays and no last played, onto a song with none, leaves today's
date on it: a known limitation rather than dropping the plays.

**No remove.** Kodi's JSON-RPC has no call that removes one song (only
`AudioLibrary.Clean`), so there is no Kodi counterpart to JRiver's `forget` and no
setting for it: the old song stays until the Clean on request removes it.

## See also

- [Settings, curation rules and profiles](settings-and-rules.md) explains profile imports.
- [Providers and network](providers-and-network.md) describes the bounded transport.
- [The write path](the-write-path.md) describes verified receipts and durable projection.
