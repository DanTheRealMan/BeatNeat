# Plex

**[Automation](../automation.md)** · Previous: [Tags, names and identifiers](tags-names-and-identifiers.md) · Next: [Playback and track links](playback-and-track-links.md)

Checking, synchronizing and repairing what Plex shows: the check and re-sync, scans and waits,
album containers, Various Artists, artist items and agent matches, playlists, posters and health.

## Repeated tracks in Plex playlists

Call `plex.playlists.repeats.audit` without arguments to list static music playlists.
Pass the selected `playlist_key` to see every entry in its original order and groups
of entries that point to the same exact Plex track. Two different rating keys stay
separate even if their titles match.

Call `plex.playlists.repeats.preview` with the same playlist key to see the proposed
order and exactly which entry IDs and original positions would be kept or removed.
Use `settings.update` with `plex_playlist_repeat_keep` set to `first` or `last`.
First is the default. Audit and preview only read the playlist.
After a stop, preview reports the playlist name and position. It leaves the receipt open and
returns no plan to confirm. Find the change with `plex.playlists.carry.list`. Preview your choice
with `plex.playlists.carry.preview` and confirm it with `plex.playlists.carry.execute`. Choose
`restore` for the saved order or `leave` to keep the current list. Then preview the repeats again.

The `plex_playlist_repeat_write_enabled` setting starts off. Turn it on before the first,
supervised scratch check on each Plex server. The shared service requires it for
`verify.execute`, `prepare` and `execute` on every interface. Audit, preview, history and Undo
are available while it is off. Removal requires the current server and version to pass the
repeat restoration check. Preview the check with `plex.playlists.repeats.verify.preview`,
using a static playlist with two distinct tracks. The result names the scratch playlist,
songs and exact track keys. It lists the creation, repeated entry add, exact position tests, comparison and
scratch deletion. Pass the returned `confirmation_id` to
`plex.playlists.repeats.verify.execute` only after approving those changes.
The selected playlist supplies the two track keys. The check works against its own scratch
playlist and requires proof of cleanup before enabling removal.

Once a removal preview returns a `plan_id`, pass it with `playlist_key` to
`plex.playlists.repeats.prepare` to issue a one-hour confirmation for that exact preview.
Pass the confirmation and the same playlist key to `plex.playlists.repeats.execute`.
Execution rechecks the exact plan and uses the confirmation once. An operation run reports
progress after each verified removal and accepts Cancel between edits. To continue after
a stop, confirm `leave` and preview the remaining repeats. For Undo, use the original
`change_id` with `plex.playlists.repeats.undo` to re-add the removed occurrences in their
original positions. Plex assigns new entry IDs to the restored occurrences. The entries the
removal kept retain their IDs. After a Plex update, repeat the restoration check for its
current version before requesting Undo. `plex.playlists.repeats.history` lists the server's recent
verification, removal and Undo receipts, including an interrupted edit's change ID.

The audit reads the complete order. Long repeat removals use one confirmation. BeatNeat saves
the full order in parts of 500 entries before removing anything. Use the returned change ID
for Undo after a stop. Undo checks the remaining entry IDs and their positions before it
restores anything.

## Make a Plex playlist from an M3U file

The desktop, terminal, HTTP API and MCP use the same
[file and song checks](../user-guide/plex.md#make-a-plex-playlist-from-an-m3u-file).
These operations create a new static audio playlist. They take no destination playlist ID.

1. Call `plex.playlists.m3u.preview` with the absolute local `path` and optional `name`.
   The file name without its extension is the default. If `suggested_name` is present,
   ask which free name to use and preview again. A name already in use blocks creation.
2. Review `tracks`, `missing`, `repeats`, `encoding` and `entries`. Each entry gives its
   file `line`, `path`, `method`, `outcome`, `reason` and resulting `position` when kept.
   For a repeat, `first_line` gives the line kept. Read other pages with only `preview_id`,
   zero-based `offset`, `limit` from 1 to 100 and optional `skipped_only`. The default
   is all lines in file order. Both `total` and the zero-based `first_skipped` refer to
   the selected view. Paging never changes the preview.
3. Missing matches block creation by default. Only if the person chooses to leave them
   out, preview the path and name again with `allow_missing` set to `true`. Show the
   final name, count and all omissions before asking for confirmation. A new preview
   for this path replaces the previous one.
4. After confirmation, call `plex.playlists.m3u.execute` with only the ready preview's
   single-use `confirmation_id`. It expires in one hour. The operation checks up to
   1,000,000 songs in pages of 250 and reads back the final order. It returns
   `change_id`, the verified song count and `same_name`. If another playlist
   took the name during creation, show the warning in `message`.
5. For `interrupted`, check Plex and the change in `plex.playlists.recipes.list`.
   Never retry creation blindly. When asked to undo, call `plex.playlists.m3u.undo`
   with the `change_id`. An unknown new playlist ID gives `abandoned` without a removal.
   Undo refuses a changed server, library, playlist or song order.

Song matching uses the exact spelling first, recognizes QNAP volume aliases and
accepts a different case or accent encoding only for a unique match. A separate
file on disk or a competing Library record rules out that match. Expanding
letters, such as replacing ß with ss, cannot identify a song. A changing
Plex library restarts the read at most twice. Unsupported lines show their text
with account details and parameters removed from links.

HTTP uses authenticated POST requests under `/v1/plex/playlists/m3u/` with `preview`,
`execute` or `undo`. MCP tools use the corresponding names `plex_playlists_m3u_preview`,
`plex_playlists_m3u_execute` and `plex_playlists_m3u_undo`. The terminal uses
`automation call` with the dotted operation name and a JSON object in `--input`.

Operation runs report progress while checking the library and while verifying the
new playlist. When Plex gives a total, preview counts the library songs checked.
Creation counts the verified songs in the new playlist. Cancel is available during
the initial checks. After the write starts, wait for verification before using Undo.

### Keep an unfinished Plex playlist

For imports and recipes, `plex.playlists.recipes.list` returns the available actions
in each Plex change's `recovery` list. The corresponding Undo operation defaults to
`mode=undo`. It reports `gone` if the same server confirms the playlist is
absent before Undo begins. A confirmed removal or a verified recovery of an
interrupted Undo returns `undone`. For an M3U import, Undo names the original
music library if Settings now selects a different one. Keeping an unfinished
change only requires the original server.
When `keep` is available, pass the same `change_id` and `mode=preview_keep` to
that Undo operation. Show the returned playlist name and warning. Only after
confirmation, pass `mode=keep`, the same `change_id` and the returned
`confirmation_id`. It expires after one hour or a new preview of that choice.
The result `kept` closes the change permanently without editing Plex. Finished
changes offer only ordinary Undo.

## Rule-based Plex playlists

Call `plex.playlists.recipes.save` with a name and either a rule or an ordered `track_ids` list.
The optional `playlist_key` targets one exact static audio playlist. Existing playlists made in
Plex require `plex_playlist_refresh_existing`. List recipes, eligible targets and change receipts
with `plex.playlists.recipes.list`. It holds the newest 50 receipts of all recipes; pass
`recipe_id` for the newest 50 of one recipe.

A preview asks Plex about each folder of the matching tracks. As an operation run it reports how
many tracks are found, and Cancel ends it before the next question.

For a playlist file, set `file_path` to an absolute `.m3u` path inside a mapped Navidrome
library and omit `playlist_key`. With `include_targets`, listing reports whether a file
destination is available and suggests the folder when there is one mapping. The same preview,
execute, Undo and operation run calls work for a file. A file preview expires after 20 minutes.
Execute returns `file_path` and `change_id`. It writes only after confirming the exact saved
rule, before bytes and proposed order. Undo requires the exact receipt and verifies the
current file before restoring the backup or retiring the created file.

In a rule, `energy` and `valence` match confirmed bands. Use `"Unknown"` for an axis without
a confirmed band. Use `energy_range` or `valence_range`
for inclusive bounds on the current indexed model score. Each range has finite numeric `min`
and `max` fields. Choose one band or one range per axis.

```json
{"name":"Measured drive","rule":{"energy_range":{"min":0.06,"max":0.3},"valence":"Positive"}}
```

The [band mappings](../user-guide/plex.md#rule-based-plex-playlists) use the validated local
Mood model splits. Numeric previews include `axis_range_note` and `unmeasured_energy` or
`unmeasured_valence` for eligible tracks missing a current score. Named known bands still
report `unknown_energy` or `unknown_valence` for missing confirmations.
Numeric previews and key-and-energy ordering bind `include_low_confidence_scores`. Set
`mood_playlist_include_low_confidence` through `settings.update` to choose the policy.
It defaults to true. False requires a band confirmed in Review on each ranged axis or on
Energy for ordering.

Set `rule.order` to `"key_and_energy"` to order the matches by key, tempo and measured Energy.
The default `"as_listed"` is omitted when the recipe is stored or returned. An approved
`track_ids` list keeps its supplied order when you leave the order unset.

The optional top-level `sort` selects a metadata `field` and `descending` direction, such as
`{"field":"decade","descending":true}`. A random order uses the field `"random"` and a fixed
integer `seed`. Keep the seed constant through preview and execution. Changing it makes a new
ordering and requires a new preview. Use either this sort or the rule's key-and-energy order.

One seed gives each song a lasting place: when songs come or go, all others keep their order, in
Plex playlists and playlist files alike. For an existing playlist, `new_random_order` tells whether
the songs that stay change their order. That is so after a new seed, after changes made in Plex,
and once for a playlist written before 0.9.9.

A rule's optional `metadata` list combines field comparisons. An example is
`{"field":"album_artist","operator":"contains","value":"The Asters"}`. Numeric fields
support `"is"`, `"at_least"`, and `"at_most"`. A `source_filter` with source
`"library"` or `"review"` also uses the captured filter at preview time. Plex cache
filters use the current configured Library cache. Recipe values never select a cache path.

A key-and-energy preview adds `musical_key`, `camelot_key`, `bpm` and `energy` to each proposed row.
An unavailable measurement is `null`. Tracks missing any of the three inputs follow the measured
tracks in their original order. `order_summary` reports `compatible_transitions`,
`measured_transitions`, `max_bpm_change`, `max_energy_change` and `missing_tracks` among the
proposed tracks. `omitted_tracks` counts rule matches beyond the first 500 in the proposed order.
All previews report `match_count` for known rule matches and `kept_count` for proposed tracks.
`missing_order_tags` counts matched tracks without usable key or BPM. When that count is
positive, `read_tags_operation` offers the existing tag-read job. Confirmation binds the
proposed order, displayed measurements, score policy, summary and counts.

For a Plex destination, show every title and path in `unmatched` before asking to write
the matched songs in `after`. A path must identify one song in Plex. With no matches,
the preview is blocked. Sync to Plex and preview again to include newly matched songs.
For a BPM sort, `missing_bpm` counts songs without a tempo.

To remove a saved recipe, call `plex.playlists.recipes.delete.preview` with its `recipe_id`.
Pass that ID and the returned `confirmation_id` to `plex.playlists.recipes.delete`.
The latest preview of either kind replaces the previous preview for the same recipe.
The Plex playlist and change receipts stay available.

Preview using `plex.playlists.recipes.preview` and pass its `confirmation_id` with the matching
`recipe_id` to `plex.playlists.recipes.execute`. Each recipe keeps its latest issued
confirmation for one hour and accepts it once.

To look at rules before saving them, pass `recipe` (the same document `plex.playlists.recipes.save`
takes) in place of `recipe_id`. The answer has the same orders and counts with `unsaved: true`,
`recipe_id: null` and `confirmation_id: null`. To look at unsaved edits of a saved recipe, pass
both: they are compared with that recipe's playlist or playlist file, and the answer names its
`recipe_id`. Nothing is stored, so it can never be applied: save the recipe, then preview it by its
`recipe_id` alone.

A preview that can be affected by unindexed
musical tags includes the count and the `plex.playlists.tags.read` operation. Use the shared run
controls to monitor, pause, continue or cancel those reads. While a read is queued or running,
`plex.playlists.tags.read` returns that run instead of starting a second one.
The program that holds the writer also starts this read in the background when Library songs
wait for their tags that no read tried in the last week (see
[Rule-based Plex playlists](../user-guide/plex.md#rule-based-plex-playlists)). That run reads two
files at a time, waits while other work runs, pauses as `source_unreachable` while the Library's
folder does not answer, and skips the songs it tried lately. A drain pauses it; nobody waits for
it to be idle. A read you start reads every waiting song; calling `plex.playlists.tags.read` while
the background read runs makes that read go on at full speed over every waiting song.
Its result counts the songs whose tags could not be read (`unavailable`, `tried_before`) and, when
there are any, the files it never opens because the last scan could not read them (`scan_errors`) or
could not reach their folder (`not_found`). The tags of every file were read only when all four are 0
or absent. `gone` counts the files that are no longer there; nobody has to read them.
**Undo** uses the resulting `change_id`
with `plex.playlists.recipes.undo`. Commands change Plex playlist entries through its API and
keep an append-only record of prior order and each command intent.
After Plex acknowledges a deletion, BeatNeat verifies that the complete playlist
list omits the ID. If the reply was lost or someone removed the playlist by hand,
the same server must also return HTTP 404 or an explicitly empty container for
that playlist. The current account might have lost access. If another change is
open, finish it first. These checks also apply to M3U imports.

For a Review filter, Execute checks the selected tracks, available roots and the entire saved
settings document before using the confirmation. A setting changed while the playlist is being
prepared requires a fresh preview. Tracks that start matching during selection are considered
on the next preview.
[Plex Media Server API](https://developer.plex.tv/pms/).

## Plex music sidecars

The local export is opt-in through `plex_music_nfo_enabled`. It needs one scanned audio path and
a recovery folder. See the [Plex user guide](../user-guide/plex.md#plex-music-sidecars) for the
supported fields, folder layout and Plex version.

| Operation | Arguments and result |
|---|---|
| `plex.nfo.audit` | `path`, `kind` (`album` or `artist`). Read-only. Returns the exact XML, the destination, the existing file's evidence and its text (`existing_xml`, null when it is not UTF-8 text). |
| `plex.nfo.preview` | `path`, `kind` (`album` or `artist`), `replace_existing` (default false). Returns exact XML, destination, existing file evidence and a 20-minute confirmation ID. |
| `plex.nfo.execute` | `confirmation_id`. Rechecks the current files and consumes the newest exact preview for the destination. Returns the durable operation ID. |
| `plex.nfo.undo` | `operation_id`. Verifies and saves the written sidecar in managed recovery. For a replacement, restores and verifies the original bytes. |
| `plex.nfo.check` | `operation_id`. Use after refreshing the item in Plex. Reads the exact mapped item and compares the written fields. Results are matched, different or unavailable. A matching Plex value can also come from another source. |

Use the same names with `automation call`. Typed MCP names use underscores. See the
[operation reference](reference/plex-operations.md) for HTTP paths and argument types.
`history.list` shows the journal under `plex_nfo_transactions`. Activity groups the events
into one sidecar receipt and links its Undo.

## Plex health

**Plex health.** Every Plex request tells a process-wide tracker whether Plex answered (its state
is kept in `<data folder>/plex-health.json` across restarts). `system.status`'s `plex_health`
(`configured`, `availability`: `state` `ok` / `unavailable` / `unknown`, `long_outage` after
`plex_outage_alert_minutes`, `unavailable_since`, `minutes`, `last_cause`, `last_outage`,
`next_steps`; `database_backups`; `attention`; `next_steps`; `settings`) never waits: a background
thread probes Plex and lists `plex_database_folder` every `plex_health_check_minutes`.
`database_backups` (`plex_database_backup_check`) reads Plex's scheduled backups
(`com.plexapp.plugins.library.db-YYYY-MM-DD`; `failing` when backups after the last good one are
empty or left as `-tmp`, `stale` beyond `plex_database_backup_max_age_days`, `none`,
`unreachable`, `ok`) with `last_good`, `last_good_age_days`, `failed_since_last_good`, `backups`,
`live_database_bytes`, `message`, `next_steps`. `plex.status` adds `available` and `health` and,
when Plex does not answer, returns `available: false`, `error` and `health` instead of refusing.

<a id="the-plex-check-and-planned-batches-0782"></a>
## The Plex check

**Why.** Checking written files in Plex and planning large batches by hand is error-prone: a
verifier that starts from a selection's old rating key chases the new item a rename made Plex add
with a title search, fails on multi-part items and flags correct Various Artists originals as
"still under VA"; hand-planned duplicates batches need a split-expansion loop when a batch names
only part of an album; and a bulk restore by hand sends one `duplicates.restore` per copy. The
check and the planned batches below do this in the tool.

**The check.** `plex.check` takes 1-100,000 paths: the files as written, or the paths of a selection
made before Full Auto renamed them (each followed through the Library's path history,
`plex_check_follow_renames`; `followed`). Each file is found in Plex by its exact path, as
`plex.sync` finds it (the cached identities re-read, the items Plex created, exact-path and folder
queries, the bounded fallbacks), so the new item a rename made Plex add is found by its path and
reported `rekeyed` with `rating_key_before` (from `rating_keys`, a map of path to the selection's
key, or the tool's identity cache). An item with several media parts is read part by part
(`plex_parts`; `stale_parts`: a part whose file is gone, the name before a rename; `shared_with`:
another existing file Plex merged into the item), and a file Plex holds only as another item's extra
part is found by a folder query.

The file's tags and cover are compared with Plex's track (title, artist, album artist, album, date:
`differences`, `different_fields`), its album container (`album_differences`: title, artist, year;
reported, not part of the status) and the poster (`artwork_content_status`, `plex_check_artwork`).
Each file is:

- `synchronized`, or `different` (the fields);
- `not_in_plex`: no Plex item holds its exact path (`not_in_plex_folders` lists the folders whose
  checked files all are, as `plex.check.folder` input);
- `misfiled`: Plex files it under an artist its tags do not name (`misfile.reason`
  `unrelated_artist`, `real_artist_under_various_artists`); naming variants of one act are no
  misfile (`plex_check_misfile_similarity`), and a Various Artists original by decision (its first
  release is a soundtrack or compilation, album artist Various Artists) is correct under Various
  Artists (`va_original`; `plex_check_va_originals_correct` off reports it for review);
- `album_split`: its folder's album (folder, album tag, the album artist `plex.sync` files it under)
  is held by two or more Plex album containers (`album_splits`; `plex_check_album_siblings` reads
  each folder's other Plex tracks too);
- `not_in_inventory`: the path is no Library file, nor a former path of one.

```powershell
uv run beatneat automation call plex.check --input-file written.json
```

HTTP `POST /v1/plex/check` with
`{"paths": ["D:\\Music\\Main Library\\Spoon\\Spoon - The Way We Get By.mp3"], "rating_keys": {"D:\\Music\\Incoming\\spoon.mp3": "248931"}}`,
MCP `plex_check`. The result's `resync_paths` (the files of `different`, `misfiled` and, with
`plex_check_resync_not_in_plex`, `not_in_plex`) feed the re-sync.

**The paced re-sync.** `plex.check.resync.preview` checks the files again and binds the files of the
chosen `statuses` (default above; `album_split` on request) and the optional `fields` into a
`confirmation_id`: at most `plex_check_resync_max_paths` files, in batches of whole folders
(`plex_check_resync_batch_size`). `plex.check.resync.execute` takes `resync_paths` back with the
confirmation and runs the existing `plex.sync` per batch (its preview, then its execute with that
confirmation: files Plex does not list get a targeted scan of their folder first; the album
containers a sync splits are merged as always), pausing `plex_check_resync_pause_seconds` between
batches, then checks the files again (`plex_check_resync_verify`; `verification.remaining_paths`).
A failed batch stops the re-sync unless `batch_failure_policy` is `continue`
(`remaining_batches`); as a run it stops between batches. Media files are never written.

```powershell
uv run beatneat automation call plex.check.resync.preview --input '{"paths": ["D:\\Music\\Main Library\\Spoon\\Spoon - The Way We Get By.mp3"], "statuses": ["different", "misfiled"]}'
```

**The misfile audit.** `plex.misfiled.audit` (MCP `plex_misfiled_audit`, `POST
/v1/plex/misfiled/audit`) lists files Plex holds under an artist their tags do not name, for any
artist (`plex.misfiled.list` lists only real-artist tracks under Various Artists): named `artists`
(Plex artist titles, case and punctuation folded), the artists Plex added since a time
(`added_since`, an ISO date or Unix seconds: a Plex-only sync that gives a track a new album artist
makes Plex create that artist, and its agent may match it to an unrelated one, listed in
`unrelated_agent_matches`), or the whole library (its track catalog, one page at a time). Each Plex
part is mapped to its file and the file's Library tags; rows are paged (`limit`, `offset`) or every
row streamed to a JSON Lines `report` under the app's data folder; `paths` are re-sync input.

```powershell
uv run beatneat automation call plex.misfiled.audit --input '{"artists": ["C l i m a t e"]}'
```

**A folder Plex never adds back.** `plex.check.folder` (MCP `plex_check_folder`, `POST
/v1/plex/check/folder`) reads 1-16 folders:

- their audio files with their Library tags, integrity and durations;
- name problems of the folder's path and files (`trailing_space_or_dot`,
  `smb_private_use_character`, `forbidden_character`, `not_nfc`, `longer_than_255_bytes`,
  `hidden_dot_name` ...);
- attributes or links its sibling folders do not have;
- `.plexignore` files in the folder or above it up to the mapped root;
- whether the Plex library's folders cover it;
- Plex's items with a part in the folder (one query of its path below the mapped root, so the QNAP
  volume alias matches too);
- items holding its files as extra parts (`held_as_parts_elsewhere`);
- items with the same titles whose files are gone (`same_title_elsewhere`: the names before a
  rename);
- how many sibling folders Plex lists, and a running scan.

`suggestions` then say what to try, most specific first:

1. remove the `.plexignore`;
2. rename the odd names;
3. check the folder's permissions on the NAS;
4. split or refresh the items holding the files;
5. empty the library's trash;
6. a targeted scan of the exact folder (`scan_exact_folder` with its `plex.sync.preview` arguments:
   the files, `scan_roots` the folder, `scan_required` true);
7. a forced refresh of the folder (`/library/sections/<library>/refresh?force=1&path=<the Plex
   folder>`);
8. Plex's scanner log;
9. as a last resort, a rename round trip of the folder.

**Example.** For the folder of 2026-10 (five tracks of Home On The Range present with normal tags,
siblings resolving, none added back after targeted and full scans, trash emptied, no `.plexignore`)
the diagnosis reports the five files in the Library, none held by Plex, the sibling folders Plex
lists, the library folders covering it, and suggests the forced refresh of that exact folder and the
scanner log before a rename round trip.

```powershell
uv run beatneat automation call plex.check.folder --input '{"folders": ["D:\\Music\\Main Library\\Soundtracks\\Disney\\Misc\\Home On The Range"]}'
```

## Plex comparison and synchronization

Set `plex_sync_mode` through `settings.update` (`PATCH /v1/settings`, MCP `settings_update`
or `beatneat automation call settings.update --input-file settings.json`). The choices are
`manual` (default), `prepare` (Prepare and show me) and `automatic`.

```json
{"changes":{"plex_sync_mode":"prepare"}}
```

Read `plex.followup.get` (`GET /v1/plex/followup` or MCP `plex_followup_get`).
In prepare mode `paths` lists the first `limit` waiting songs, `waiting_count` counts all of
them and `incomplete_count` includes unavailable comparisons. Review these exact paths with
`plex.sync.preview` before confirming `plex.sync.execute`. The reminder holds no confirmation.

Set `trusted_tag_folders` with `settings.update`. The same request body works with
`PATCH /v1/settings`, MCP `settings_update` and
`beatneat automation call settings.update --input-file folders.json`.

```json
{"changes":{"trusted_tag_folders":["D:/Music/Checked","!D:/Music/Checked/Incoming"]}}
```

Read the list with `settings.get`. An empty list restores ordinary behavior. The nearest
ancestor wins. A leading `!` opts a subtree out. The list stays local to this computer.
Review and Plex comparison items identify the applicable path in `trusted_tag_folder`.
Blank file tags use `review_plex` even under `clear_plex`. A missing album or album artist
holds the pair. Conflicting trusted covers leave the album poster unchanged.

Plex comparison and manual selective synchronization use the same exact-selection confirmation
contract:

```powershell
uv run beatneat automation call plex.status
uv run beatneat automation call plex.libraries.list
uv run beatneat automation call plex.compare --input-file plex-paths.json
uv run beatneat automation call plex.misfiled.list --input-file plex-misfiled.json
uv run beatneat automation call plex.sync.preview --input-file plex-paths.json
uv run beatneat automation call plex.sync.execute --input-file plex-execute.json
uv run beatneat automation call plex.folder_sync.preview --input-file plex-roots.json
uv run beatneat automation call plex.folder_sync.execute --input-file plex-folder-execute.json
```

**The input files.**

- `plex-paths.json` contains `{"paths":["D:\\Music\\Artist\\Track.mp3"]}`.
- `plex-misfiled.json` contains `{"roots":["D:\\Music"],"limit":500}` (or `{}` for the whole
  library).
- Copy the returned `confirmation_id` into `plex-execute.json` with the same paths.
- `plex-roots.json` contains one to 100 exact available saved roots, such as
  `{"roots":["D:\\Music"]}`.

**Typed routes and tools.** Typed MCP tools use the same names with underscores.

| Operation | Typed HTTP route | MCP tool |
|---|---|---|
| `plex.status` | `GET /v1/plex/status` | `plex_status` |
| `plex.libraries.list` | `GET /v1/plex/libraries` | `plex_list_libraries` |
| `plex.compare` | `POST /v1/plex/compare` | `plex_compare` |
| `plex.misfiled.list` | `POST /v1/plex/misfiled` | `plex_misfiled_list` |
| `plex.sync.preview` | `POST /v1/plex/sync/preview` | `plex_sync_preview` |
| `plex.sync.execute` | `POST /v1/plex/sync/execute` | `plex_sync_execute` |
| `plex.folder_sync.preview` | `POST /v1/plex/folder-sync/preview` | `plex_folder_sync_preview` |
| `plex.folder_sync.execute` | `POST /v1/plex/folder-sync/execute` | `plex_folder_sync_execute` |

The folder form reads every page of current inventory records. For a large selection, submit all
paths together to `plex.sync.preview`. The service compares in parts of about 5,000 and returns
one confirmation for the ordered selection. The execute call checks that selection again before
sending changes. Separate previews of parts cannot authorize a whole selection. HTTP accepts up
to 1,000,000 paths per request. For CLI calls, use `--input-file` for the JSON. The operation
leaves media bytes and Plex library-wide preferences alone.

**Keep a split album separate.** In the confirmed execute call, put `album_merge` in
`leave_out` for any song in that split. The other changes for the song are still sent.
For example, `"leave_out": {"D:/Music/Side/Song.mp3": ["album_merge", "date"]}` also keeps
the date in Plex. Use the exact path in the preview. This works with the CLI's
`automation call plex.sync.execute --input-file`, HTTP and MCP, including folder sync.
`album_merge` is only an exclusion. It cannot be included in the list of fields to write.

**What else a sync does (0.9.8).** Besides the comparison, a `plex.sync.preview` that is not an
automatic follow-up returns two lists. Sync to Plex shows both.

- `album_split_merges`: each album that Plex shows as several containers and that the sync merges
  (`album_artist`, `album`, `date`, `plex_album_count`, `paths`). It is empty while
  `merge_album_splits` is false. Since 0.9.9 it also has the albums that are apart only while Plex
  has another date for some of their tracks: the sync sends those dates first.
- `artist_container_checks`: each Plex artist that does not name the tracks' album artist, read
  once by rating key (`artist_rating_key`, `plex_artist`, `expected_album_artist`, `paths`); see
  the [album-artist container check](#plex-artist-container-check). The sync reads it again.
- `plex_artist_changes` (0.9.10): the artists that Plex shows under a name of its own, in the same
  form. A sync can't change those: Plex finds the same artist again and keeps its name. Repair the
  artist (`plex.artists.repair.preview` with its `artist_rating_key`), and give the files'
  `album_artist` to `leave_out`, so that the sync doesn't wait for it. Sync to Plex does that.

**One cover for each album (0.9.10).** Plex has one cover for an album. When its files carry
several, the album's cover is the one of its own cover file, else the one that most files carry,
else the one that Plex shows. A file with another cover compares as `synchronized`, with
`artwork_content_status` `other_album_cover` and `album_cover` (`album`, `album_artist`, `folder`,
`covers`, `files`, `files_with_the_cover`, `chosen_by`: `cover_file`, `most_files`, `plex` or
`first_file`). No sync sends it.

**A cancelled sync (0.9.10)** has `status` `cancelled` and says what Plex had got by then:
`sent_paths`, `part_sent_paths` and `unsent_paths`. Compare again to see what Plex took over.

**What was not compared (0.9.9).** `not_compared` lists what a comparison has no answer about. An
empty `differences` means a match only for a track that is not in it.

- `plex.sync.preview` and `plex.folder_sync.preview` return it. Each item of the comparison also has
  its own `not_compared` (`{check: reason}`).
- `plex.sync.execute` returns it for the tracks that it read back after the update.
  `plex.folder_sync.execute` adds what its folders leave out, as its preview does: `not_found`,
  `not_reached` and `folder`.
- In a folder sync, `not_found` files are no longer there and need nothing. Of the `not_reached`
  files nothing is known, so don't say that Plex matches.
- One entry for each check and reason: `check`, `reason`, `count`, `paths` and `message`.

| `check` | `reason` | What happened |
| --- | --- | --- |
| `tags` | `unreadable`, `not_scanned`, `not_found` | The last scan could not read the file, or has not read it yet, or did not find it. |
| `tags` | `not_reached` | The last scan could not reach the file: its drive, share or folder did not answer (0.9.10, folder sync only). |
| `artwork` | `no_answer` | The cover in the file or the one in Plex could not be read. |
| `artist` | `no_answer` | Plex gave no answer about the artist that it lists the track under. |
| `folder` | `not_scanned` | No scan has read the whole folder by the current scan rules (folder sync only). |
| `track` | `not_read_back` | The update ended before the track was read back. |

- A file whose tags were never read clears nothing in Plex, also with `clear_plex`.
- `left_in_plex` on an item is a value that differs but stays, because nobody confirmed the
  **Various Artists** tag yet: `{"album_artist": [file, plex]}`.

Use `plex.sync.undo` with the sync's `operation_id` to restore verified fields. The same operation
is available as `POST /v1/plex/sync/undo` and `plex_sync_undo`. It returns `restored`, `left`
and `unknown`. Each field needs the saved server, library, item, prior value and lock, confirmed
request and matching read-back. A later edit, an incomplete request or an older sync without
that evidence cannot authorize another write. A field left unverified needs a fresh comparison.

A merge has no Undo, so a confirmed sync merges no split album that its comparison did not list
(0.9.9). One that Plex split since is in `album_consolidation_skipped_items` with the `reason`
`unconfirmed`: preview again to merge it. The containers that Plex makes for the sync's own edits
always join their album.

Every other sync has no confirmed list: an automatic follow-up, or the sync of a job after its writes
(Apply, Full Auto, `plex.check.resync`, artist names, removed duplicates, the Various Artists repair).
It merges a split inside one folder and holds one across folders:

- `held_split_albums` in its result: `album_artist`, `album`, `date`, `plex_album_count`, `folders`,
  `message` and `next_step` (`plex.album_duplicates.audit`). A job of several batches has it in each
  batch. The `reason` in `album_consolidation_skipped_items` is `other_folders`.
- Activity has a row that names each held album.
- `CD1` and `CD2` are different folders. An album that was one container before the sync's edits is
  put together again, whatever its folders.

**Tokens and preflight.** Plex tokens remain OS-keyring references and raw tokens are rejected by
`settings.update`. Compare and Sync preflight the stored token and make a live server status request
before any comparison or targeted refresh work; missing or rejected credentials fail immediately
with a sanitized setup error.

<a id="plex-artist-container-check"></a>
**The album-artist container check.** Every `plex.sync.execute` (and so every automatic Full Auto
lane) also checks the album-artist container of each synchronized track after verification. Track
fields can converge while Plex's online music agent matched a newly created artist to an unrelated
one (for example tracks tagged "Mark-Almond" listed under an unrelated artist, guid
`plex://artist/...`). The container's current title and guid are read by rating key (batches of 64)
and compared with the expected album artist.

The title must name the expected album artist by exact folded identity
(`plex_artist_names_same_identity`). Both names are equal after folding:

- case, whitespace, punctuation and its look-alikes (typographic apostrophes, quotes and dashes,
  U+2044 for "/");
- "&"/"+"/"and";
- number words;
- a leading "The".

"Various Artists" matches only "Various Artists". A name that merely contains the other or is
similar does not pass (otherwise "Dan O'Day" would pass for "Alan O’Day" when Plex's agent matched
the local artist to the wrong MusicBrainz entry, guid `mbid://…`). "The B-52's" and "The B‐52’s", or
"AC/DC" and "AC⁄DC", are one artist.

A track whose Album Artist is still `different` after the sync's retries is checked too when its
container is an online agent match, because Plex shows the agent's name for it and a direct Album
Artist edit cannot move it away; under a local artist such a track stays an ordinary difference.

**Unmatching a wrong container.** A different container is unmatched (`PUT
/library/metadata/{key}/unmatch`, through the shared Plex write ceiling, then re-read and the tracks
re-verified) only when:

- its guid is an online agent match (`plex://`, and `mbid://`, `com.plexapp.agents.lastfm://` and
  `com.plexapp.agents.plexmusic://`; never `local://` or a `…agents.none`/`…localmedia` guid);
- neither the expected album artist nor the container is Various Artists;
- the album artist is authorized for every affected track;
- every track Plex has in that artist (its complete `allLeaves` membership) is an inventory file
  expecting the same album artist.

Otherwise nothing is changed and the tracks are reported: their verification row becomes `different`
with an `album_artist` difference and a `plex_artist_mismatch` object, and `attention_items` carry
`kind: plex_artist_mismatch`. Reasons are `mixed_container`, `container_has_unknown_tracks`,
`container_membership_unavailable`, `not_an_online_agent_match`, `various_artists_expected`,
`various_artists_container`, `album_artist_not_authorized`, `unmatch_rejected: ...` and
`still_unrelated_after_unmatch`. The reason code stays in the `plex_artist_mismatch` object; the
attention item's `message` says it in plain words.

The result adds `plex_artist_agent_unmatched_count`, `plex_artist_mismatch_count` and
`plex_artist_mismatch_items` (`artist_rating_key`, `expected_album_artist`, `plex_artist_before`,
`plex_guid_before`, `plex_artist_after`, `plex_guid_after`, `paths`, `track_count`, `action` =
`unmatched` or `reported`, `reason`). Full Auto combines them over its lanes, emits one
`plex_artist_mismatch` event per artist and reports `plex_artist_agent_unmatched_count` in
`batch_completed`. Cancellation stops the check before the next artist.

**Tracks Plex files under Various Artists.** `plex.misfiled.list` finds tracks whose tags are
verified but that Plex still files under Various Artists. Arguments: `paths` (exact inventory paths)
or `roots` (1-100 available saved roots), or neither for the whole library, plus `limit` (1-100,000,
default 1,000). A track qualifies only when:

- research confirmed its current tags (inventory `identification_state = identified`,
  `review_state = not_ready` and the reason *Provider identification matches current managed tags
  and existing artwork.*);
- its Album Artist tag (ID3 `TPE2`, MP4 `aART`) and Artist name a real artist;
- its Album is set;
- no soundtrack or compilation original was applied;
- the file has no compilation flag (ID3 `TCMP` or `TXXX:COMPILATION`, MP4 `cpil`; an unreadable flag
  excludes the track);
- a fresh `plex.compare` (no artwork download, no alias lookup) shows its Plex album artist as
  Various Artists.

Tracks tagged "Various Artists" or flagged as compilations are never listed: they stay under Various
Artists by design, because synchronizing a kept compilation creates a one-track album. The result
has:

- `scope` (`paths`, `roots` or `library`), `scope_count` and `checked_count` (compared with Plex);
- `items` (`path`, `title`, `artist`, `album_artist`, `album`, `plex_album_artist`, `plex_album`,
  `plex_rating_key`, `plex_artist_rating_key`, `different_fields`);
- `paths`, `count`, `misfiled_count` and `truncated`;
- `skipped_counts` (`tags_not_verified`, `various_artists_tags`, `no_album`,
  `various_artists_original`, `not_in_plex`, `plex_album_artist_matches`, `plex_other_album_artist`,
  `compilation_flag`, `compilation_flag_unreadable`);
- `lookup_performance`.

It writes nothing; pass `paths` unchanged to `plex.sync.preview`, then `plex.sync.execute` with its
`confirmation_id`. The tool stores no Plex metadata between runs, so the operation always compares
with Plex live. HTTP: `POST /v1/plex/misfiled` with `{"paths": [...]}`, `{"roots": [...]}` or `{}`,
and optional `limit`; MCP: `plex_misfiled_list`.

**The artwork fingerprint cache.** Remote perceptual artwork fingerprints are retained for seven
days and unchanged local embedded-art fingerprints for 30 days in a bounded, non-secret cache;
failed reads expire after 15 minutes. Fingerprint work runs inside the bounded comparison workers so
a large batch does not retain every decoded image. A changed Plex connection clears that cache.

**Post-upload convergence.** During post-upload convergence, only the affected remote thumbnail
entries are invalidated before each bounded retry so a pre-upload Plex rendition cannot be mistaken
for the current image for seven days. One exact album-parent upload retry is allowed. A valid Plex
rendition that remains perceptually different afterward is labeled
`alternate_valid_image_after_exact_retry`; it remains auditable and is never claimed as equal.
`plex.compare` returns `artwork_performance` cache-hit, computed-fingerprint, eligible-track, and
elapsed-time counters.

**One upload per album parent.** During execution, track-level artwork differences that resolve to
the same current Plex album parent are collapsed to one canonical upload, choosing the readable
embedded cover with the largest pixel area and payload. Final per-track verification still exposes
siblings whose local images genuinely disagree.

**The batch helper.** The batch helper `scripts/run_various_artists_batch.py` supports
`--selection <preview-selection.json>` and repeatable `--exclude-prefix <windows-folder>` controls.
It revalidates every exact Inventory ID/path/file, rejects a reused selection if it has moved under
an excluded folder, and avoids a second full-catalog enumeration. Fresh selection remains bounded to
10,000 tracks; a larger run is accepted only from an explicit exact reusable selection and is still
split into independently confirmed 1-256-path transactions. The helper expands chunk-local phase/mix
ETA into complete-batch ETA using measured completed-chunk rates and records processing, final Plex
verification, and true end-to-end durations separately.

<a id="plex-path-identity-cache"></a>
**The path identity cache.** Exact Plex path-to-rating-key identities also persist for 30 days in a
bounded non-secret cache keyed to a digest of the saved Plex configuration. The cache stores neither
credentials nor Plex metadata. Every hit is resolved through a fresh bounded rating-key metadata
request; missing, expired, or path-mismatched identities are evicted and fall back to exact path
discovery.

**Exact spelling first.** Path matching binds every requested path to an item with its exact
spelling first, and a folded match (letter case, display punctuation such as a U+2019 apostrophe or
U+2010 hyphen, the QNAP alias) is refused when the item's own Plex path, mapped back through the
Windows-to-Plex root mapping, is another file that still exists in the folder (or cannot be
checked). Why: a renamed "-Copy(1)" duplicate can differ from an untouched original only by such
typography; bound to the original's item, every later sync would overwrite the original's Plex
metadata. Such a copy stays `not_in_plex` until Plex scans it, then matches its own item; a
genuinely renamed file whose old name is gone still matches its old item until Plex rescans.

The same rule applies when identities are cached and when cached identities are used, and the first
lookup after the cache is loaded drops every cached cross-file mapping.

**Paths exactly as Plex returns them.** The Plex client keeps every media part's `file` and every
library `Location` path exactly as Plex returns it: repeated and leading or trailing whitespace are
part of the path (only an empty, blank or NUL-bearing value is rejected). So a file such as "Weird
Al Yankovic - White And Nerdy.mp3" (two spaces) matches its Plex item; the collapsed spelling is
another file and never matches.

**Lookup counters.** `plex.compare` reports `lookup_performance.persistent_identity_hits`,
`catalog_path_queries`, `catalog_identities_indexed`, `indexed_path_queries`,
`catalog_miss_memo_hits`, `track_count`, and elapsed lookup seconds. A Plex configuration change
clears both Plex caches.

**The miss memo.** A path that one complete lookup (index probe, title fallback and the full catalog
pass) did not find is looked up with the index probe only for the next 10 minutes
(`catalog_miss_memo_hits`), until this service requests a Plex scan. Why: one unindexed track would
otherwise make every comparison page the whole catalog (about a minute on a catalog of 190,000
tracks), and a sync compares 15-25 times while it polls and verifies. An exact path Plex indexes
meanwhile is still found by the index probe; the memo lives only in memory.

**Scans after a rename.** Automatic synchronization after a rename scans only the affected source
and target directories (collapsed to shallow distinct roots), while up to eight path-stable metadata
updates continue beside the accepted scan; a one-folder rename never widens to the complete saved
music-library root. After that parallel lane settles, residual title/artist/album/date re-parenting
uses a bounded publication poll before album-parent artwork is selected. Only exact rows that still
differ receive one bounded parallel metadata retry, reported as `metadata_retry_count`, followed by
another exact verification; already synchronized rows are never resubmitted.

**Artwork after re-parenting.** Artwork is re-evaluated after every metadata re-parenting update,
even when the pre-update Plex parent already had the correct image, because Plex may create a new
parent without a poster. This prevents tracks formerly grouped under one generic Plex compilation
parent from racing each other's artist/album repair or silently losing their cover after the parent
changes.

**The mutation ceiling.** All Plex mutations within one shared service instance are admitted through
one adaptive ceiling of eight active requests. This ceiling spans both Full Auto Plex lanes and
covers track metadata, clear operations, album-parent artwork, Artist-level enrichment, and section
scans. A transient HTTP 429/500/502/503/504, unavailable server, timeout, connection reset, or
connection refusal halves the current ceiling and starts a bounded cooldown. Thirty-two consecutive
successful mutations restore one slot, up to the configured ceiling.

Validation errors and rejected HTTP 400 requests remain exact item failures and do not globally
throttle unrelated work. Read-only comparison queries remain under their existing independent
bounds. `plex.sync.execute` and automatic lane results expose the process-lifetime
`plex_mutation_concurrency` snapshot; the combined Full Auto result carries the newest snapshot
rather than summing overlapping lanes.

**Preflight with an explicit scan root.** When an automatic post-rename transaction already has an
explicit scan root, preflight performs only cached/rating-key and indexed physical-path probes. It
skips lookup for not-yet-indexed destinations until the targeted scan. Automatic follow-up uses
bounded recent-item, exact-path and title lookups. The catalog fallback runs during the overnight
check or when the user selects **Check now**. Local embedded-cover reads and Plex artwork downloads
remain bounded and parallel.

**Headless image decoding.** Headless perceptual hashing uses Pillow with an 8,192-pixel edge and
32-megapixel decoded-size ceiling, so CLI, API, and MCP Plex comparisons never invoke Qt image
decoding. This preserves network/disk overlap and prevents malformed or unusual covers from
terminating a headless process in `Qt6Gui`.

The behavior is shared by desktop, CLI, HTTP API, and MCP because it lives in the common comparison
service. Provider image validation, Full Auto embedding/downscaling, canonical-cover resolution, and
oversized Plex upload conversion also use bounded Pillow decoding, so background artwork workers
never create Qt image objects with GUI-thread affinity.

**What a comparison returns.** `plex.compare` and `plex.sync.preview` return a `comparisons`
collection containing the exact source path, Plex path, match status, rating key, `match_strategy`,
optional `match_diagnostic`, and a `differences` mapping. Each differing field maps to `[mp3_value,
plex_value]` with display casing preserved. The desktop renders that same transport-neutral payload
as the sortable **File / Field / MP3 Track / Plex Database** confirmation table. `not_in_plex` means
no unique path match exists in the current response; the desktop labels it **Pending automatic scan
and match** because confirmed execution performs the required scan and retry without a separate
manual action.

**Provider artist aliases.** Each item also exposes `effective_expected`, `empty_field_policy`,
`preserved_plex_fields`, `plex_import_suggestions`, `provider_artist_aliases`, and
`artwork_content_status`. Provider aliases are accepted when they are bound to the selected
candidate's provider recording ID or when the expected name reverse-resolves to exactly one stable
MusicBrainz artist identity. Ambiguous normalized names fail closed.

Credited, canonical, sort, and explicit provider alias names accumulate in the local provider alias
graph and can be reused across different recordings by the same artist; loose artist-name similarity
never creates an alias. Conservative display punctuation, including optional quotation marks, is
normalized. Upgrade migration `0048_backfill_provider_artist_aliases` derives this graph from
retained sanitized MusicBrainz evidence without a new provider request.

Repeated comparisons within one service lifetime reuse a bounded normalized artist-cohort cache.
`compare_plex` exposes its per-call `cache_hits`, `cache_misses`, and `cached_artist_cohorts` as
`artist_alias_performance`, so every interface and batch helper can audit the optimization without
exposing artist names.

**The displayed Artist.** Plex's displayed Artist is synchronized from the specific track Artist
when one is present. A generic `Various Artist` or `Various Artists` Album Artist therefore cannot
overwrite a known performer; a specific Album Artist remains the fallback when the track Artist is
empty or itself generic. Desktop, MCP, HTTP API, and CLI all use this same comparison and update
rule.

**Finding songs in a large library.** With over 2,000 unknown paths and catalog lookup
enabled, BeatNeat reads the whole catalog once. Smaller selections start with indexed paths.
A complete pass keeps up to 500,000 path identities for 30 days. Every hit needs fresh metadata
in batches of up to 64 items and a check of the file path. No tags are taken from the cache.

For 30 minutes the same service can check missing paths against the songs Plex has added since
that pass. A partial reply leaves the ordinary lookups in place. A scan cancels this shortcut.
Set `refresh_catalog` to true in `plex.sync.preview` to read the catalog again. When comparing
in parts in a desktop worker, use one service and wrap the calls in
`with service.plex_sync_comparison():`. Request a refresh on the first part only. The service
writes changed identities in pieces at the end and replaces the cache file after it closes.

Stale or path-mismatched identities are evicted and fall back to indexed path lookup, followed by
title-assisted and full paged exact-path fallbacks only for unresolved paths. Catalog fallback pages
in 1,000-track windows. The client:

- explicitly requests every nested Media/Part/file value required by PMS API 1.x;
- compares case-, Unicode-, and display-punctuation-normalized canonical paths;
- permits a different QNAP mount prefix only when one candidate has a unique longest relative path
  suffix of at least filename plus parent folder.

A Plex item whose catalog title and artist are wrong can therefore still resolve by its physical
file path; ambiguous aliases remain unmatched. Plex's `totalSize` pagination field is optional; the
client keeps requesting pages until the wanted paths resolve or Plex returns an empty page, and
fails closed if Plex repeats a page. Whether your server names it on its play history:
`history_total_named` in `plex.plays.status` (true, false, or null before a read of the history).
Conservative display aliases (`The Artist`/`Artist` and `+`/`&`) compare as equivalent without
creating an artist rewrite.

**A specific track Artist over a generic Plex credit.** When the media track Artist is specific, the
Plex track Artist or Album Artist is generic, the media album is empty, and Plex already has an
album, synchronization safely repairs the track Artist independently and reparents Album Artist
while resending the existing Plex album unchanged; the result reports an explicit album-preserved
warning.

**Blank media fields.** Settings define what happens when a media field is blank but Plex has a
value:

- preserve it (default);
- flag it for review;
- or clear only supported Album/Date fields.

Empty Title/Artist and artwork deletion are never automated.

**Artwork comparison and upload.** Artwork comparison downloads bounded same-origin covers in
parallel and uses a resize/re-encode-tolerant perceptual fingerprint, so two present but different
images never appear synchronized. Artwork sync uploads a bounded, signature-validated embedded cover
directly to the exact matched track's Plex album-parent `posters` endpoint. This follows Plex's
music hierarchy and updates the album's other tracks without redundant per-track imports.

Album Artist/Album edits complete and their bounded convergence window re-reads the track's current
album parent before the separate parallel artwork phase begins; a cover is therefore never uploaded
to the stale compilation parent from before Plex re-parented the track. Uploads enforce Plex's 10 MB
body ceiling; oversized decoded images are smoothly reduced and re-encoded before network I/O. The
metadata-agent refresh remains a fallback only when the current container no longer exposes a
readable front cover.

Artwork verification participates in the same bounded eventual-consistency polling rather than being
declared terminal immediately after Plex accepts the upload or fallback refresh.
`item_refresh_count` remains the compatibility counter for accepted direct artwork uploads or
fallback refreshes. Response fields are restricted to the metadata and media-path facts required by
comparison. These optimizations and fail-closed rules are shared by CLI, API, MCP, and desktop
calls.

**The Artist-level refresh.** A reviewed sync skips this refresh because Plex can reread
unlocked fields on every song by the artist. Discovery stays in the requested folders, even
if Plex rejects a scan. Check `attention_items` for skipped fields that changed or could
not be verified. Unrestricted background synchronization can still take these steps after
a verified Artist or Album Artist correction:

1. resolves the current Plex Artist rating key;
2. sends one deduplicated Artist-level Refresh Metadata request per Artist cohort. This uses the
   existing agent identity to enrich biography, image, genres, and background metadata; it does not
   invoke Match/Fix Match;
3. reads the exact selected tracks again;
4. runs bounded direct-field restoration if the asynchronous refresh changed an authoritative Title,
   Artist, Album Artist, Album, Date, or artwork value.

Results report `artist_metadata_refresh_count`, `artist_metadata_refresh_skipped_count`, and
`artist_metadata_refresh_settled` separately from artwork refreshes. The wait after the Artist
refresh does not wait again for a library scan whose targeted tracks this synchronization (or Full
Auto batch) already saw indexed (`artist_metadata_refresh_settled` `true`) or that was already
waited for five minutes (`false`); see [scan waits](full-auto.md#full-auto-plex-scan-waits).

**Scans only when needed.** Comparison, exact root scans, direct metadata updates, and final
verification share one bounded operation. A selected-track synchronization whose exact physical
paths already match bypasses the Plex scanner and proceeds directly to changed-field update and
verification. Scans are reserved for unmatched discovery, explicit folder synchronization,
path-changing work, or reconciliation-disabled verification.

**Updates beside the scan.** Every path-stable changed track updates in a pool of at most eight
workers while any required root scan proceeds asynchronously. Each shallow saved root is scanned at
most once; after Plex's official `refreshing` state settles, renamed or newly indexed paths are
resolved and all selected tracks are verified. Direct Title, track Artist, and Date updates lock
only those scalar fields.

Album Artist and Album are reparented together without unsupported nested lock parameters, their
current album parents are reloaded before parallel artwork uploads, and partial dates are normalized
to valid Plex dates. The updates work regardless of the library's **Prefer local metadata** setting.
Artwork differences retain the exact-item refresh path.

**Rejected refreshes and late visibility.** Some Plex versions reject a valid path-scoped refresh,
and accepted asynchronous scans or item writes may not be visible immediately. A confirmed
synchronization polls unresolved paths and accepted field updates over bounded convergence windows.
It falls back to exactly one full refresh of the configured music section when a targeted request is
rejected or still leaves selected paths unresolved, then polls and verifies again.

A targeted failure never aborts unrelated direct updates. The result reports `targeted_scan_count`,
`library_scan_fallback_count`, `failed_items`, per-track `attention_items`, and the final
`attention_count`, so desktop, CLI, API, and MCP callers receive the same actionable outcome.

Each attention item has a `message` in plain words (the reason, the file and what to do) and
`steps`, the steps that can work, in the order to offer them:

| Step | What it means |
|---|---|
| `review_tags` | Fix the song's tags in Review. |
| `keep_plex_artist` | Keep the artist Plex lists it under (`plex.followup.keep_artist`). |
| `synchronize` | Run `plex.sync.preview` and `plex.sync.execute` again. |
| `check_now` | The same sync, which looks through the whole Plex music library. |
| `plex_settings` | Check the Plex music library and folder mapping. |

An artist Plex keeps (`kind` `plex_artist_mismatch`, with `plex_artist`,
`expected_album_artist` and `other_fields`) offers `review_tags` and `keep_plex_artist`, and
`synchronize` first only when comparing again can pass. When Plex also differs in other tags
(`other_fields`), it offers `synchronize` and `review_tags`: keeping Plex's artist answers the
artist only. The automatic follow-up drops `synchronize` once a comparison came back with the
same message.

A file Plex has not found (status `not_in_plex`) offers `check_now` and `plex_settings`. With the
same status, a file Plex lists more than one item for (`kind` `several_plex_items`) offers
`synchronize` once the extra item is gone, and an item whose path is another file's (`kind`
`other_plex_path`) offers `plex_settings` and `synchronize`; the comparison item's `plex_match`
(`none`, `several` or `other_path`) says which. Any other difference, a cover Plex did not take
(`poster_not_applied`) and an orphaned album artist offer `synchronize`. The sync's Activity row
ends with the first file's message.

**The automatic follow-up.** With `plex_sync_mode` `automatic`, the files a write changed are
synchronized after it; the files Plex still differs on stay in the follow-up of the configured
Plex library, which the overnight check retries. `plex.followup.get` (`GET /v1/plex/followup`)
reads it: `needs_you` lists each file with the same `message` and `steps` as its sync, and
`kept` the artists kept. `plex.followup.keep_artist` (`POST /v1/plex/followup/keep-artist`,
`paths`) keeps the artist Plex lists a file under: the follow-up, the overnight check and the
desktop banner stop asking about it while Plex and the tags still name the same two artists
and nothing else differs (a tag Plex later differs in too asks again).
Nothing in Plex or the file changes, a sync still lists the difference, and an Activity row
records the decision. Keep and its Undo are refused when a later BeatNeat version saved the
follow-up's notes (this version reads them but never overwrites them). `plex.followup.reopen` (`POST /v1/plex/followup/reopen`) is its Undo.

**Progress events.** Execution results include up to 10,000 ordered `progress_events` plus
`progress_event_count`. Every retained event contains `stage`, `message`, `completed`, `total`,
`elapsed_seconds`, `eta_seconds`, and `rate_per_second`; indexed-path/catalog lookup work reports
its own page or query rate and is not mixed with cheap in-memory comparisons. A confirmed preview is
cached briefly and reused only when its exact request, Plex settings, and source path/size/mtime
identities still match.

Rejected writes fail fast; accepted-write verification refetches only pending metadata paths.
Bounded retry events carry the actual remaining wait, unpredictable Plex scan events use
`eta_seconds: null` and display **ETA calculating**, and active calculated work is clamped above
zero so `0s` means complete. The desktop streams those events live. Synchronous API, MCP, and CLI
clients receive them in the final response and own transport-level streaming and cancellation.

**Cancellation.** The desktop exposes **Cancel Plex Sync** while comparison or execution is active.
Cancellation is cooperative: it stops before the next bounded Plex request, retains completed
read-only comparison work, and records a started execution as `CANCELLED` in the Activity journal. A
scan or refresh already accepted by Plex cannot be recalled and may still finish asynchronously.

API, MCP, and CLI calls are request-scoped, so their calling client owns cancellation rather than a
separate global cancel operation; `system.capabilities` reports `plex.sync.cancel` as an intentional
desktop-only interaction.

**A changed connection.** Changing any Plex connection field through `settings.update` clears the
desktop's saved Test & Discover proof, preventing an older configuration digest from becoming
authoritative again if values are later changed back. The next desktop Sync therefore requires
another successful Test & Discover and save.

## Various Artists albums stay together

A compilation must show as one album in Plex, not as separate albums of the same name and cover
under each track artist. Example: a track tagged album artist Various Artists, album "The Best Of
Jukebox Rock", filed by Plex as an album of its own under the track's artist, beside the folder's
Various Artists album.

**Why.** A sync that sets Plex's album artist of a file tagged "Various Artists" to its track
artist sends each such track to an album of its own under its track artist; a check and an artist
repair that use the same rule call the split synchronized and can refile a stray Various Artists
item's tracks to their track artists. Files Plex scanned before their album artist was written
Various Artists stay under the track artist for the same reason. The rule below prevents both; see
the [developer guide](../developer-guide.md).

**The rule** (`plex_various_artists_tag_authority`, default `enforce`). A file belongs to a Various
Artists album when its album artist is a Various Artists name in any language ("Various Artists",
"VA", "Various", "Vários artistas", "Verschiedene Interpreten" ...) or, with no album artist, its
compilation flag is set (read read-only for such files only, at most 5,000 a call). An album artist
that names an act (a composer's soundtrack: *Film soundtrack by one composer*,
`album_choice_film_composer_soundtrack_artist`) is that act's album.

Such a file is filed under "Various Artists" (a Plex Various Artists item in any language counts):
every `plex.sync` (the re-sync, Full Auto, Review writes, duplicate removals, tranche jobs and the
artist-name unification) sends the album artist edit, merges the folder's album containers
(`same_folder_split`, proven one album by `one_folder_various_artists_tags`) and then, once empty,
the containers the tracks left (`various_artists_leftover`; one Plex already removed is `gone`; one
holding other tracks, an agent match or another title is kept and reported), each merge journaled in
`plex_album_merge_events` and verified. The sync result adds `various_artists_leftovers`
(`candidate_count`, `merged`, `gone`, `kept`). `allow_track_artist` files such tracks under their
track artist instead.

**The check.** `plex.check` reports a Various Artists album's track under another artist as
`va_split` ("A Various Artists album filed under the track artist ..."; reason `va_split`; tags
carry `compilation`), counted in `counts` and `va_split_count`; `va_split` is a default re-sync
status and a `statuses` value of `plex.check.resync.preview`; `compilation_flags_read` /
`_unread` count the flags read. `plex.misfiled.audit` lists them with reason `va_split`
(`counts.va_split`).

**The audit** `plex.various_artists_splits.audit` (read-only; an operation run that stops between
pages). Arguments: `limit` (1-5,000, default 200) and `offset` (folder albums), `album_limit`
(0-5,000, default 200), `folders` (only these folders), `refresh` (default true; false reuses the
last snapshot up to ten minutes old), `compilation_reads` (0-100,000, default 5,000), `report`.

| Field | Meaning |
|---|---|
| `counts` | `plex_tracks`, `parts`, `unmapped`, `not_in_inventory`, `in_inventory`, `va_tagged`, `va_tagged_under_various_artists`, `split_tracks`, `split_albums`, `split_album_titles`, `split_folders`, `split_artists`, `compilation_flags_read`, `compilation_flags_unread` |
| `items` | per folder album (most splits first): `folder`, `album`, `track_count`, `plex_album_count`, `plex_albums` (rating key, title, artist, track count), `plex_artists`, `various_artists_albums` (the folder's album already under Various Artists), `compilation_flag_only`, `paths` (50) |
| `albums` | per album title: `track_count`, `plex_album_count`, `folder_count`, `plex_artist_count`, `folders` |
| `paths`, `unit_count`, `truncated`, `report` | the listed items' paths, all folder albums, paging, the JSON Lines report |

`compilation_flags_unread` counts the files left out by the limit and those that could not be read,
here and in `plex.check`.

**The repair.** `plex.various_artists_splits.repair.preview` (`folders`, `limit`: a pilot of whole
folder albums up to that many tracks, smallest first; `refresh`; refused under
`allow_track_artist`) returns `paths`, `folders`, `batches` (whole folders,
`plex_check_resync_batch_size`), `pause_seconds` and `confirmation_id` (the paths and the
re-sync settings). `.repair.execute` (`paths`, `confirmation_id`; an operation run that stops
between batches; resume runs again) checks each batch, journals `STARTED` for each track still
split (what Plex showed: album, album artist, rating keys), runs `plex.sync` for those tracks
(fields artist, album artist, album), checks them again and journals `REPAIRED` (under Various
Artists now), `UNVERIFIED` or `FAILED`. A track no longer split is skipped
(`already_under_various_artists`, `not_split_now`, `not_in_plex`). Result: `run_id`, `counts`,
`batches` (each with `sync`: `operation_id`, merges, `leftover_merged_count`,
`leftover_gone_count`, `leftover_kept_count`), `remaining_batches`. `.journal` (`run_id`,
`states`, `limit`) lists the runs and the tracks.

`POST /v1/plex/various-artists-splits/audit` with `{"limit": 50}`, then
`POST /v1/plex/various-artists-splits/repair/preview` with `{"limit": 50}` and
`POST /v1/plex/various-artists-splits/repair/execute` with
`{"paths": ["..."], "confirmation_id": "..."}`; MCP `plex_various_artists_splits_audit`;
`automation call plex.various_artists_splits.audit`. Desktop: Tools > Duplicate albums > More > Repair Various
Artists Splits….

## Decided Various Artists tags

A split repair that files every Various Artists-tagged track under Various Artists would also move
tracks whose Various Artists tags nobody decided (hits collections ripped with compilation tags,
identification not started or unresolved), which often belong to artists and original albums.
Only decided tags count by default.

**Decided Various Artists tags** (`plex_various_artists_split_repair_scope`: `decided_only`,
default; `all`). A file's Various Artists album artist is decided when BeatNeat wrote
it (the applied proposal, a written twin's values or a reviewer's own values name a Various
Artists album artist in any language), research decided the song's original is a soundtrack or
compilation (the applied proposal carries `original release is a soundtrack or compilation v1`),
a reviewer kept the tags with "Verified correct as is", or its album is one of
`plex_various_artists_convention_albums` (titles separated by commas, or one per line; default `Comedy, Test Tones`,
matched without case or extra spaces). Every other Various Artists-tagged file is undecided:

| Where | Undecided Various Artists tags (`decided_only`) |
|---|---|
| `plex.various_artists_splits.audit` | Not in `items`; `needs_research`: `counts` (`needs_research_tracks`, `needs_research_albums`, `needs_research_album_titles`, `needs_research_folders`, `needs_research_artists`), `unit_count`, `items` and `albums` (as the splits', up to `album_limit`), `note`, `next_step` (`library.deep_research` with the first 20 units' paths); `counts.va_tagged_undecided` and the same `needs_research_*` counts; `scope`; `needs_research` lines (`"kind": "needs_research"`) in the JSON Lines report |
| `.repair.preview` | Never selected; `needs_research_track_count`; the confirmation binds `plex_various_artists_split_repair_scope` and `plex_various_artists_convention_albums` |
| `.repair.execute` | A track the check now calls `va_needs_research` is counted in `counts.needs_research` and never journaled or synchronized |
| `plex.check` | Status `va_needs_research` ("left where Plex has it; research the track"; not misfiled, not a re-sync status), `va_needs_research_count`; the check document's settings add `plex_various_artists_split_repair_scope` |
| `plex.misfiled.audit` | Not misfiled; `counts.va_needs_research` |
| Every post-write sync (`plex.sync`, Full Auto, Review writes, removals, tranche jobs) | Expects the album artist Plex shows now (a file Plex does not list yet: the track artist), so it never moves such a track; the comparison flags `various_artists_undecided` |
| `plex.artists.audit`, `plex.artists.repair.*` | Leaves such a track unjudged (`unknown_reason` `va_undecided`) |

## One Various Artists item

A search for "Various Artists" in Plex should find one artist, not several. A library can hold
several artist items for Various Artists: the agent-matched "Various Artists" (guid
`plex://artist/<id>`) holding the compilations, "Vários artistas"
(`mbid://89ad4ac3-39f7-470e-963a-56509c546377`: MusicBrainz's Various Artists, named in another
language by Plex's agent) and unmatched "Various Artists" items (`tv.plex.agents.none://`) Plex
creates when syncs set the album artist on new albums. `plex.artists.merge` refuses them (it is
built for real artists with a canonical spelling), so a dedicated consolidation merges them:

| Step | What it does |
|---|---|
| `plex.artists.various.consolidate.preview` | reads the library's artist items; a Various Artists item is titled Various Artists in any language (Various, VA, V.A., Vários artistas, Varios artistas, Verschiedene Interpreten, Artistes divers, Artisti vari, ...; case, accents and punctuation aside) or matched to MusicBrainz's Various Artists. The primary: the agent-matched item titled exactly Various Artists, then any agent match, then the item titled Various Artists, then the most albums. An item titled with such a name but matched by Plex's agent to another online artist is refused (`matched_to_another_artist`: a real act). Each item is read again (title, sort title, guid, locks) and each other item's tracks; `confirmation_id` binds them, the plan and the settings; `retitle` names Various Artists when the primary holds another title; `retitle_sort` names the sort title Various Artists when the primary is titled Various Artists but sorted under another name (`from`: for example an item still sorted under one of the merged artists' names); `kind` is `merge`, or `title_only` when no item is left to merge but the title or sort title needs the fix |
| `plex.artists.various.consolidate.execute` | with that `confirmation_id`: re-plans (any change refuses), journals the merge (the artist journal, class `various_artists`), sends Plex's merge, verifies (the items gone, the primary's guid kept, every track they held now under the primary), then sets title and sort title Various Artists (locked with `plex_artist_repair_lock_titles`) and verifies it. `retitle_sort` sets the sort title Various Artists with its lock (the title and its lock sent unchanged), journaled (step `retitle_sort`) and verified (Plex omits a sort title equal to the title, so an absent one with its lock set is the one sent); a title-only consolidation sends no merge (journal `consolidation`: `title_only`). Not undoable by the tool; the journal keeps the merged items |
| after a sync | with `plex_various_artists_after_sync` (default on), every Plex sync whose files carry a Various Artists album artist reads the artist items Plex added since it began and merges the Various Artists ones into the primary the same way (`various_artists` in the sync result: `none`, `completed`, `attention`, `failed`, `unavailable`; a failure never undoes the sync) |

`POST /v1/plex/artists/various/consolidate/preview` with `{}`, then
`POST /v1/plex/artists/various/consolidate/execute` with
`{"confirmation_id": "<from the preview>"}`; MCP `plex_artists_various_consolidate_preview` /
`_execute`; `automation call plex.artists.various.consolidate.preview`.

## Plex regrouping

**Plex regrouping.** `plex.regroup.preview` (read-only; `paths` 1-1,000) groups the written files by
the album their tags name and finds:

- the container whose title and artist match (`exact`, else `title_only`);
- the other containers holding the album's tracks to merge into it (within one folder; under
  `plex_regroup_scope` = `tags_agree` across folders whose tags agree);
- those refused (`shared_container`: it holds another album's tracks).

An album without a container is `target_missing` with the folder round-trip advice, bound for a
targeted folder scan when `plex_regroup_missing_album` = `targeted_scan`.

- `plex.regroup.execute` (`paths`, `confirmation_id`) scans those folders first, then merges each
  album's containers into its target, journaled in `plex_regroup_events` (`STARTED`, then `MERGED`,
  `UNVERIFIED` or `FAILED`) and verified by `plex.check`; `results`, `counts`, `run_id`,
  `scanned_folders`, `not_ready`.
- `plex.regroup.journal` (`run_id`, `limit`; the entries and the recent runs).
- `plex.regroup.undo` (`regroup_id` or `run_id`: the merged tracks reparented to the album title and
  artist their containers had; Plex gives them new rating keys).

**After a write.** Under `plex_regroup_after_write` = `regroup` (default) `plex.check.resync` and a
tranche's Plex step regroup the albums their check reports as split or misfiled (`report` lists the
preview; `off`); their summaries add `not_in_plex_after_scan` (files Plex still does not have after
the scan) and `regroup`. `plex.check`'s `album_splits` add per container `guid`, `year`,
`artist_rating_key` and the files' `original_date_frames`, and a `next_step`:
`plex.album_duplicates.consolidate.preview` with the `group_ids` for one artist and title, else
`plex.regroup.preview`.

## Regroup verification

**The regroup's verification waits for Plex.** `plex.regroup.execute` (and the resync's and a
tranche's regroup) asks `plex.check` up to `plex_regroup_verify_attempts` (4) times; before each
later check it waits for Plex's library activity to end and `plex_regroup_verify_delay_seconds`
(30) more. The verification (in the result and the journal's `MERGED` / `UNVERIFIED` event) adds
`attempts`, `waited_seconds`, `tries` and `settle`. Why: a merge Plex has not settled yet would
otherwise be journaled UNVERIFIED although it settles minutes later.

## Tracks whose tags Plex did not take

**Tracks whose tags Plex did not take.** Plex can file a changed or untagged track under an
unrelated artist (its log then says "No match for hash" and "Found existing artist by name").
`plex.check` adds:

- `ignored_tags_count`;
- `ignored_tags` (`path`, `rating_key`, `reasons`, `container`), only when the container is not
  titled as the tags' album. The `reasons`:
  - `no_track_artist_or_date`: Plex has no track artist and no date while the file has both;
  - `unrelated_container`: the container's artist is neither of the tags' artists
    (`unrelated_artist` or `va_split`);
- `ignored_tags_next_step` (`plex.regroup.preview` with their paths).

**Moves of their own.** Under `plex_regroup_ignored_tags` = `move_tracks` (default)
`plex.regroup.preview` plans each such track as a move of its own (`moves`: `rating_key`, `path`,
`reasons`, `from` (the container it leaves), `staying` (its other tracks), `values` (album, album
artist, the date and a differing track artist), `former` (the Plex track artist and date)). The
preview adds `ignored_tags_count`, `ignored_tags_paths` and `move_count`, and the confirmation
covers the moves. A container holding two albums' tracks is split track by track, never merged or
renamed.

`plex.regroup.execute`:

1. sends each move (Plex files a reparenting edit into a new container, creating the album when
   absent);
2. merges the album's new containers within the folder into one (an agent match first, then the one
   holding most tracks);
3. verifies with `plex.check`.

The journal's `STARTED` event carries the moves and the final event `moved`, `merged`,
`check_statuses` and `apart_paths`. `plex.regroup.undo` moves each track back to a container named
as before (the album, album artist and date it had; a track artist the move set stays). `report`
lists the tracks only. `plex.check.resync` and a tranche's Plex step run it after every write (the
tranche's Plex summary adds `plex_ignored_tags`, and its regroup also takes `va_split` and
`different` tracks).

## The post-scan sweep

**The post-scan sweep.** A later Plex scan can misfile written tracks that no step checks again
(Plex's log: "No match for hash", "Found existing artist by name", "Creating album '<another title>'
for artist '<artist>'"); the sweep finds them.

`plex.post_scan_sweep.preview` (read-only; HTTP `POST /v1/plex/post-scan-sweep/preview`, MCP
`plex_post_scan_sweep_preview`; `after_rating_key`, `limit` 1-20,000) lists the tracks Plex created
above the watermark, maps them to the library's paths and runs `plex.check`. The watermark is the
newest track rating key the sweep checked; a track Plex adds, or adds again after a failed hash
match, gets a new key. The preview returns `status` (`no_watermark`, `nothing_new`, `checked`),
`new_tracks`, `complete`, `newest_rating_key`, `unmapped_tracks`, `checked`, `counts`,
`repair_paths` (misfiled, va_split), `regroup_paths` (album_split), `ignored_tags_paths`, `errors`,
`confirmation_id`.

`plex.post_scan_sweep.execute` (`confirmation_id`; HTTP `POST /v1/plex/post-scan-sweep/execute`, MCP
`plex_post_scan_sweep_execute`):

1. re-synchronizes `repair_paths` with the re-sync engine (`plex.sync`'s per-track edits, journaled,
   then the regroup) and regroups `regroup_paths` when `plex_post_scan_sweep` = `automatic` and
   `plex_sync_mode` = `automatic` (else `mode` = `report` with `report_reason`);
2. then moves the watermark to `newest_rating_key` when the listing was complete
   (`watermark_after`); without a watermark it records the newest track (`status`
   `watermark_recorded`).

**On the server.** The API server runs the same sweep every 5 minutes (first after 60 s) while it
holds the writer lease, accepts writes and runs nothing else; a draining server sweeps nothing. The
state is one `app_settings` document (`plex-post-scan-sweep-v1`: `library_key`, `watermark`,
`last_sweep_at`, `last_origin`, `last_summary`, `last_error`).

<a id="album-splits-after-a-plex-sync-0749"></a>
## Album splits after a Plex sync

Tracks of one album must show as one album in Plex after a sync. A sync repairs a track's Album
Artist or Album with Plex's reparenting edit (`artist.title.value` and `album.title.value` in one
`PUT /library/sections/{key}/all?type=10&id=...`). Plex files the track under the artist of that
name (found, or created once), but always into a new `local://` album container without a date, even
when the same album already exists under that artist: eleven edits of one album's tracks make eleven
containers.

Plex documents no track edit that moves a track into an existing album; it documents the merge (`PUT
/library/metadata/{primary}/merge?ids=...`). So every sync merges what it split, right after its
edits (`automation/plex_album_split_repair.py`).

**When.** Inside `plex.sync.execute` (and `plex.folder_sync.execute`, Full Auto's Plex lanes, the
artist-name unification's sync and its Undo), after the verification polls, the residual retries
and any Artist enrichment refresh with its wait and re-verification, before the artist-container
check. Every sync runs it; a sync that reparented nothing makes no extra Plex request apart from
one read at its start.

**What is merged.**

1. *Exact release cohorts*: the sync's tracks of one Plex artist, album artist, album and date whose
   album containers hold exactly those tracks. An empty Plex date (a container made by a reparenting
   edit has none) does not drop a track from the cohort; a date Plex holds that differs from the
   tags does.
2. *Same-folder splits*: for the tracks the sync reparented, the Plex artist's containers with the
   same album-title identity (`album_title_identity`, editions kept apart, placeholders such as
   "[Unknown Album]" never) that hold tracks of the same folder.

   The artist's containers are the catalog's (`PlexClient.list_albums_of_artist`,
   `type=9&artist.id=`): the artist's `/children` leaves out the containers Plex files as
   compilations or live albums, and a reparenting edit's own `tv.plex.agents.none` container can be
   one, so such a split would go unseen. When Plex does not return the artist's albums (or returns
   another artist's), the folder is reported as `albums_unreadable`, never taken as a folder without
   a split.

   The containers that are the sync's own are merged into the container that was there before (an
   agent match first, then the most tracks, then the oldest), or into the first of its own. A
   container is the sync's own only when:

   - it is not an online agent match;
   - every track it holds was reparented by this sync;
   - it was not the album of any of the sync's tracks before the edits;
   - its rating key is greater than the library's highest album rating key read when the sync
     started (`PlexClient.latest_album_rating_key`: `GET
     /library/sections/{key}/all?type=9&sort=id:desc`, one row).

   Any other container is never merged; it is reported.

The duplicate-album rules (`decide_group` through `PlexAlbumDuplicateAuditor.analyze`: the member
files' album tags from the inventory, sampled MusicBrainz release ids, provider aliases) decide
every group first: different agent releases, an album-artist conflict, an edition conflict, a
MusicBrainz release-group conflict, a year conflict without proof, Various Artists without proof or
a placeholder title keep it apart. When they keep the existing container apart from the sync's own,
the sync's own containers are still merged among themselves if the rules agree on them. The parallel
update pass also runs one reparenting edit per album artist before the rest of that artist's edits,
so Plex finds the artist by name instead of creating it twice.

**Journal and verification.** Each merge is one `plex_album_merge_events` operation (the
duplicate-album journal; `plex.album_duplicates.journal` lists it): `STARTED` before the request
with `origin` (`plex.sync` or `library.artist_names.unify`), `cause` (`exact_release_cohort`,
`same_folder_split` or, for an album that a confirmed sync took apart, `own_pieces`), `batch_id` (the sync's or unification's operation id), `folder`, the primary
and every container with its title, year, guid, added date, album-level play count and rating,
folders, exact track rating keys and whether it is the operation's own; `MERGED` or `FAILED`; then
`VERIFIED` or `UNVERIFIED` (primary present, no duplicate left, exactly the union of the tracks
under it, title and artist unchanged; bounded re-reads). There is no automatic Undo.

**Result fields** (`plex.sync.execute`, each Full Auto lane and their combination, the
unification's `plex_sync` and `plex_album_splits`):

| Field | Meaning |
|---|---|
| `album_consolidation_group_count`, `album_container_merge_count` | Verified merges and the containers they removed (both passes). |
| `album_consolidation_skipped_count`, `album_consolidation_skipped_items` | Exact cohorts left apart: wider membership, unreadable, or the keep-separate rules (with their reasons). |
| `album_splits` | The albums that Plex split when a confirmed sync moved their songs: `album_rating_key` (the album that they left), `release`, `source_paths` and `together` (true: one album again). Counted from what Plex answers after the last request. `needs_one_date`: a new preview offers no merge, because the dates of the songs differ or are missing. |
| `songs_apart` | Songs in an album of their own beside the one that they belong to: they did not get into the album that the preview's `album_joins` named, or Plex listed them only after the preview. `path`, `release`, `album_rating_key` (the album that they left) and `needs_one_date`. |
| `album_locations` | For each listed file, `path`, the song's `rating_key`, its first album key (`before`), whether the album had a title (`titled`), and the album and artist keys from the final read (`after`, `artist`). An empty key means unknown. |
| `album_unconfirmed` | Files whose final album Plex did not confirm. A completed sync with any such file returns `attention`. An album can be reported together only when all its songs have the same confirmed final album key. |
| `album_consolidation_checked` | The same-folder check ran (false only for a client that cannot read albums). |
| `album_consolidation_split_count` | Same-folder splits found for the reparented tracks. |
| `album_consolidation_verified_count`, `_unverified_count`, `_failed_count` | Outcomes of every journaled merge; an unverified or failed merge is also in `failed_items` (status `attention`). |
| `album_consolidation_kept_separate_count` | Splits the keep-separate rules keep apart. |
| `album_consolidation_items` | Each merge: `group_id`, `operation_id`, `cause`, `artist`, `artist_rating_key`, `title`, `folder`, `primary_rating_key`, `duplicate_rating_keys`, `expected_track_count`, `outcome`, `verification`. |
| `album_consolidation_remaining`, `_remaining_count` | Each split left: `folder`, `title`, the containers (`artifact`, `not_artifact_reason`: `agent_match`, `holds_other_tracks`, `existed_before_the_edits`, `created_before_the_operation`, `start_unknown`), `reason` (`keep_separate` with `keep_separate_reasons`, `not_this_operation`, `merge_disabled`, `start_unknown`, `unreadable`, `cancelled`; `albums_unreadable`, the artist's albums were not returned, so the folder was not checked and `containers` is empty) and `own` (a container of the operation's own is still apart). The count includes `albums_unreadable`. |
| `album_consolidation_own_split_remaining_count` | Remaining splits with `own` true. |
| `album_consolidation_cross_artist` | Folders whose tracks of one album sit under two or more Plex artists because their album-artist tags differ (`artists`: rating key, `album_artist_tags` with counts); reported only, fixed by making the tags agree. |
| `album_consolidation_watermark` | The library's highest album rating key at the start (null when it could not be read). |

Existing splits that a sync did not create (for example folders with two or more single-track
`local://` containers of one artist and album) are not merged by a sync;
`plex.album_duplicates.audit` lists them and `.consolidate` merges them on confirmation.

## A busy Plex after batch writes

Right after a batch write Plex rescans the changed files; a heavy read can then stay unanswered
past the 10 s timeout. ([How it works](../business-logic/plex-synchronization.md#plex-read-retry-0758).)

**Errors name the cause.** A Plex request that got no answer fails with `Plex server is unavailable
(no response within 10 s).`, `(connection refused)`, `(connection reset)`, `(incomplete
response)` or `(connection failed)`; HTTP 429/502/503/504 keep `Plex rejected the request with
HTTP 503.`. After retries the message adds `Gave up after 4 attempt(s) over 47 s.`.

**Reads are retried.** Every operation's Plex reads (tracks, albums, artists, playlists, status)
that Plex did not answer are sent again after 2, 4, 8 and at most 15 s, up to
`plex_read_retry_attempts` (4) sends, within one `plex_read_retry_seconds` (120 s) window per
operation; afterwards that operation's unanswered reads fail at once. Refused requests and every
change to Plex (edits, uploads, merges, scan requests) are sent once. Both settings are in
`settings.get` / `settings.update` and Settings > Plex and media servers.

**Fewer heavy queries.** Plex's `file=` filter matches part of a path, so each track lookup costs
Plex a pass over the whole library. `plex.compare`, `plex.sync.*`, the post-write checks and every
other path lookup query a folder once for the files it holds (exact path matches only; every other
file keeps its own query). Results are unchanged.

**`library.release_ids.repair.execute` → `plex_album_groups`** (with `check_plex_albums`, the
default):

```json
{"status": "checked", "tracks_found": 255, "artists_checked": 100, "artists_total": 100,
 "groups": [{"group_id": "34923:paranoid", "status": "consolidate", "...": "..."}],
 "mergeable_group_ids": ["34923:paranoid"],
 "next_action": "plex.album_duplicates.consolidate.preview",
 "albums_source": "artist_listings", "elapsed_seconds": 34.6,
 "performance": {"track_lookup_seconds": 6.9, "album_groups_seconds": 27.4, "album_groups": {}},
 "plex_reads": {"attempts_per_read": 4, "window_seconds": 120.0, "reads": 522,
                "requests_sent": 522, "retried_reads": 0, "recovered_reads": 0,
                "failed_reads": 0, "waited_seconds": 0.0, "unavailable_causes": {},
                "window_closed": false}}
```

The artists' albums come from the section listing filtered by artist (`albums_source`
`artist_listings`; `library_catalog` when Plex did not return a complete filtered listing). When
Plex still does not answer:

```json
{"status": "unavailable", "reason": "Plex server is unavailable (no response within 10 s). Gave up after 4 attempt(s) over 47 s.",
 "cause": "timeout", "attempts": 4, "files": ["D:\\Music\\...\\01 Song.mp3"], "file_count": 256,
 "retry": {"operation": "plex.album_duplicates.audit", "arguments": {"status": "consolidate"},
           "covers": "the whole library, these files included"},
 "next_action": "plex.album_duplicates.audit", "groups": [], "mergeable_group_ids": [],
 "note": "The repaired files are written and stay as they are; ...", "plex_reads": {}}
```

`failed` has the same shape for any other Plex error (without `cause`/`attempts`). The files are
committed either way; `status` of the repair itself is unchanged.

**`library.artist_names.unify.execute` → `plex_sync`** that still fails: `status` `unavailable` or
`failed`, `reason`, `message`, `cause`, `attempts`, `files`, `media_apply_retained: true` and

```json
"retry": {"operation": "plex.sync.preview", "then": "plex.sync.execute",
          "arguments": {"paths": ["D:\\Music\\...\\AC_DC - Back in Black.mp3"],
                        "fields": ["album", "album_artist", "artist"],
                        "scan_required": true, "scan_roots": ["D:\\Music\\AC"]}}
```

Call `plex.sync.preview` with `arguments`, then `plex.sync.execute` with the same arguments and
the preview's `confirmation_id`: exactly that sync, for exactly those files; it also carries their
waiting playlist entries. `plex_album_splits` and `plex_sync.exact_credits` name their files the
same way. **`plex.sync.preview` / `.execute`** take optional `scan_roots` (folders the targeted
scan covers) and `scan_required` (default `true`); `.execute` takes optional `fields` (`title`,
`artist`, `album_artist`, `album`, `date`, `artwork`; all by default) and `leave_out`
(`{path: [fields]}`, fields of single files that it doesn't change; also for
`plex.folder_sync.execute`). HTTP
`POST /v1/plex/sync/preview` / `execute`, MCP `plex_sync_preview` / `plex_sync_execute`, CLI
`automation call plex.sync.preview --input '{...}'`.

**The consolidation preview** (`plex.album_duplicates.consolidate.preview`) and its verification
read an artist's albums from the same filtered section listing, so a group of compilation or live
albums is planned with all of the containers the audit listed (the artist's `/children` listing
omits them). An unknown artist is `not_a_duplicate_group`. The album split check
and the unification's Plex artist merges read it too ([an artist's albums from the
catalog](#an-artists-albums-from-the-catalog)).

<a id="duplicate-plex-albums-0744"></a>
## Duplicate Plex albums

Plex's music scanner assumes one album per folder, so one album held in several folders (copies from
other collections, one folder per disc, a stray track in a compilation folder) becomes several album
containers under the same artist even when every tag agrees, and tags that disagree (album artist,
title spelling, year) split it further. A large library can hold thousands of such groups (for
example one well-known album six times under its artist, with one Plex agent match).

**Grouping.** Albums are grouped by their Plex artist (rating key) and the title identity of
`domain/plex_album_duplicates.album_title_identity`: case, accents, typographic dashes, quotes and
apostrophes (and their look-alikes such as U+2044 and U+2236), punctuation, `&`/"and", a leading
"The" and disc suffixes (`CD1`, `Disc 2`, `[Disc 1]`, `, Disc 1`, `(Disc One of 2)`) do not count.
Edition words in a qualifier (`(Deluxe)`, `[Mono]`, `- Remastered 2009`, `(Live)`, `- Single`,
`(Tour Edition)`) are kept apart as editions; a qualifier without one stays part of the title
(`Greatest Hits (1971-1975)` is not `Greatest Hits (1976-2001)`), and edition words outside a
qualifier are the title itself (`Live at Leeds`, `Remasters`).

**Audit (read-only).** `plex.album_duplicates.audit` arguments: `artists` (names, matched by folded
identity: "The Beatles" also finds "Beatles, The") or `artist_rating_keys` (1-100 each), `status`
(`all`, `consolidate`, `keep_separate`; decided from the catalog alone, `filter.status_basis`),
`limit` (1-500 groups, default 100), `offset`, `details` (default true), `max_tag_reads` (0-100,000,
default 2,000), `refresh` (re-read the album catalog instead of the 10-minute cache) and `report`.
The album catalog is read in pages of 2,000 (`GET /library/sections/{key}/all?type=9`, about 0.6 MB
and 0.4 s a page; PMS drops `size`/`totalSize` when fields are restricted, so paging stops at a
short page) and cached for the following pages. Only the requested page's groups are read in detail:
each container's complete track list (`/library/metadata/{album}/children`, 8 in parallel), the
files' local paths through the Plex mapping, their album tags from the current inventory row (album
artist, album, year) or, when there is none, from the file, and the MusicBrainz release and
release-group ids of three files per container (first, middle, last).

File reads stop at `max_tag_reads` (`tag_reads.capped`); a file not read counts as `unknown`. With
`report: true` every selected group is analysed in chunks of 64 and streamed to
`<data>/reports/plex-album-duplicates-<UTC>-<id>.jsonl` (a `header` line, one `group` line per
group, a `summary` line) so no response holds the whole library; the result gives `report.path` and
its summary and the first `limit` items.

Each item: `group_id` (`"<artist rating key>:<title key>"`), `artist`, `title`, `containers` (rating
key, title, year, guid, `agent_matched`, `track_count`, `folders`, `formats`, `editions`,
`disc_suffix`, `added_at`, `view_count`, `user_rating`, `role` primary/duplicate), `status`
(`consolidate` or `keep_separate`), `cause` and `causes`, `agent_identity` (`one_agent_match`,
`agent_match_with_unmatched`, `all_unmatched`, `different_agent_matches`), `proof`,
`primary_rating_key`, `duplicate_rating_keys`, `keep_separate_reasons` with
`keep_separate_messages`, `folders_disjoint`, `tag_disagreements`, `tag_sources` and, with
`details`, `same_folder_parts` (below). The response
also has `catalog` (groups, extra containers and counts by status, cause, agent identity and reason
for the whole library), `page_summary`, `tag_reads`, `performance`, `durability` and `undo`.

What was not compared: `artists_not_found` (the names in `artists` that no album's artist has) and
`albums_without_artist` (albums that Plex lists without an artist, in the whole library).

**`same_folder_parts`.** With `plex_album_consolidation_mixed_groups` on `same_folder_parts`, a group
can have copies inside one folder and others elsewhere. The field then says what a consolidation
would do:

- `merged`: one entry for each folder, with `primary_rating_key`, `duplicate_rating_keys` and
  `folders`;
- `staying_rating_keys`: the copies that stay as they are.

It is null when the group merges as one or stays separate.

| Cause (first that applies) | Meaning |
|---|---|
| `album_artist_tag_differs` | The files' album-artist tags are spelled differently ("Eagles" / "The Eagles"). |
| `title_spelling_differs` | Titles or album tags differ in case, dashes, quotes or apostrophes. |
| `disc_suffix_differs` | A title carries a disc suffix ("Remasters" / "Remasters Disc 2"). |
| `edition_differs` | The titles name different editions. |
| `year_differs` / `year_missing` | Plex's years differ, or only some containers have one. |
| `same_agent_match_folders_only` | Identical tags and one agent match; only the folders differ. |
| `folders_only_no_agent_match` | Identical tags, no agent match; only the folders differ. |
| `no_visible_difference` | Nothing differs and the containers share a folder. |

| Keep-separate reason | Never merged because |
|---|---|
| `placeholder_title` | Plex's `[Unknown Album]` (tracks without an album) is not one album. |
| `different_agent_releases` | Plex matched the containers to two or more agent albums. |
| `album_artist_conflict` | Most files of one container name another album artist than most files of another, and the names are not aliases (folded identity, "X, The", or the local MusicBrainz alias graph). A stray file does not decide. |
| `edition_conflict` | Different editions, and not every container shares one agent match. |
| `release_group_conflict` | Two containers' sampled files name different MusicBrainz release groups (a container's group is the one most of its samples carry); containers matched to the group's one agent album count as one. |
| `year_conflict_unproven` | Plex years more than a year apart without one agent match or one release group across every container. |
| `various_artists_unproven` | A Various Artists title without one agent match or one release group across every container. |
| `too_many_containers` | More than 256 containers (Plex merges at most 255 into one). |
| `container_unreadable` | Plex did not return a container's complete track list. |

The primary of a group that can be consolidated is the container matched to the group's agent
album, then the one with the most tracks, then the oldest (lowest numeric rating key).

`tag_disagreements.fields` lists, per field (`album_artist`, `album`, `year`,
`musicbrainz_album_id`, `musicbrainz_release_group_id`; MusicBrainz ids among the sampled files
only), the values with counts, `missing`, the `target` (the primary's most common value, else the
group's) and `files_to_change`; `plan.files` (at most 500) gives each file's path, field, current
and target value. That is the data a later tag write would need; this version writes no tags.

**Consolidation.** `plex.album_duplicates.consolidate.preview` takes all selected distinct `group_ids`,
re-reads each artist's albums (the section listing filtered by the artist,
`/library/sections/{key}/all?type=9&artist.id={artist}`) and the groups' containers,
refuses groups that are no longer duplicates, whose artist cannot be read or that must stay
separate (`refused`), and binds the rest into `confirmation_id`: server, library, and per group the
primary, the duplicates and every container's title, artist, guid, year, folders and exact track
rating keys.
Each group in `groups` shows the primary, the duplicates with their track keys and
`album_level_user_data_not_carried_over` (duplicates with an album play count or rating). The
preview also returns `plex_effects`, `durability`, `undo` (`available: false`) and
`media_files_changed: false`. With nothing to merge `confirmation_id` is null.

`plex.album_duplicates.consolidate.execute` with the same `group_ids` and the `confirmation_id`
recomputes the preview and refuses the whole batch on any difference (a track added or moved, a
container gone, a different primary, a new keep-separate reason).

A merge has no Undo and a batch can take long, so each group is read once more just before its own
merge: the artist's album list and the tracks of the group's containers, never the library. A group
that is no longer what was confirmed gets the `outcome` `changed`: nothing is sent or journaled for
it, and the other groups go on. A group Plex cannot list then is `failed`, also without a merge.

For each group that is merged it appends `STARTED` to `plex_album_merge_events` (migration `0061_plex_album_merge_events`; the event carries
the primary, every container's title, year, guid, added date, album play count and rating, folders
and track rating keys), sends `PUT /library/metadata/{primary}/merge?ids=...` through the shared
Plex write coordinator, appends `MERGED`, then verifies with bounded polls (0, 0.5, 1, 2, 4, 8 s):
the primary still exists with its title and artist, it is the only container of the artist with the
group's title key, and its tracks are exactly the union of the containers' tracks. The group ends
`VERIFIED`, `UNVERIFIED` (with the findings: `one_container_remains`, `missing_tracks`,
`unexpected_tracks`, `title_unchanged`, `artist_unchanged`) or `FAILED` (Plex refused; nothing
merged).

One group's failure never stops the others. The batch is recorded in History (Plex synchronization
events); the result has `batch_id`, `status` (`completed` when every group is verified, else
`attention`), per-group `outcome`, the counts and `changed_count`. Library-wide Plex preferences are never read or
changed. A batch can take longer than one request may: submit it as an operation run
(`operations.runs.submit`), which reports each group and runs to its end once it started.

**Effects in Plex.** Plex documents that merged items become the first-selected item (the primary).
From Plex's item model (not documented by Plex): each track keeps its own item (rating key) and so
its play count, rating, play history and playlist entries (playlists hold tracks, not albums); the
duplicate album items are removed, and their album-level rating, edits (title, sort title, poster,
genres, moods, styles, labels), collection memberships and added date are not carried over.

**No automatic Undo.** PMS has a split command (`PUT /library/metadata/{id}/split`; python-plexapi
offers it for albums), but Plex documents Split Apart only for movies, shows and artists and only
when the files sit in separate folders. What it does to a merged album is not documented, and it
would create new album items rather than restore the merged ones with their album-level data. The
tool does not call it. `plex.album_duplicates.journal` (`limit` 1-1,000, `group_id`) lists every
merge with its original containers and tracks so a merge can be reviewed, or split by hand in Plex
Web, against it; merges whose journal stops at `STARTED` or `MERGED` are listed as interrupted.

**Durability.** A merge is stored in Plex's database: the merged album keeps its tracks across
later scans and metadata refreshes while the files stay unchanged (a merged album keeps holding all
its folders weeks later). A new folder with the same
album becomes a new container (one album per folder), so the audit lists the group again; a member
file whose tags change can be filed into another album when Plex rescans it. The durable fix is to
make the tags agree (album artist, title spelling, year, MusicBrainz release group), from each
group's `tag_disagreements.plan`. Groups whose tags already agree differ only by folder; only
removing redundant copies (or one album per folder) keeps new containers from appearing.

| Interface | Audit | Preview / execute | Journal |
|---|---|---|---|
| HTTP | `POST /v1/plex/album-duplicates/audit` | `POST /v1/plex/album-duplicates/consolidate/preview`, `.../execute` | `POST /v1/plex/album-duplicates/journal` |
| MCP | `plex_album_duplicates_audit` | `plex_album_duplicates_consolidate_preview`, `plex_album_duplicates_consolidate_execute` | `plex_album_duplicates_journal` |
| CLI | `automation call plex.album_duplicates.audit` | `automation call plex.album_duplicates.consolidate.preview` / `.execute` | `automation call plex.album_duplicates.journal` |

```powershell
uv run beatneat automation call plex.album_duplicates.audit --input '{"artists": ["The Beatles", "Eagles"], "limit": 50}'
uv run beatneat automation call plex.album_duplicates.audit --input '{"report": true, "max_tag_reads": 100000}'
uv run beatneat automation call plex.album_duplicates.consolidate.preview --input '{"group_ids": ["10146:revolver"]}'
uv run beatneat automation call plex.album_duplicates.consolidate.execute --input-file consolidate-execute.json
uv run beatneat automation call plex.album_duplicates.journal --input '{"limit": 20}'
```

## Mixed duplicate-album groups

**Mixed duplicate-album groups.** `plex.album_duplicates.consolidate.preview` / `.execute` take
`scope` (`group`, default, or `same_folder`). Under `plex_album_consolidation_mixed_groups` =
`same_folder_parts` (default) a group whose containers sit in several folders, one folder holding
two or more, is planned in parts: each folder's containers (joined when they share a folder) are
decided on their own and become an entry with `part` (`index`, `folders`, `of_containers`,
`other_containers`); the containers alone in other folders are listed in `held_cross_folder`
(`reason` `cross_folder_waits_for_duplicates`). A part's merge is journaled with its folder and
verified with the other containers left in place (`part_merged`). `scope` = `same_folder` merges
same-folder parts only and refuses a group whose containers all sit in different folders
(`cross_folder_only`); the stale-frames rewrite's `after_verify` step (the default of
`stale_frames_rewrite_consolidate`) and `plex.check`'s split `next_step` use it. Example: an
album's two containers in one folder merge, while its container in another act's folder waits.

## Plex artist items

When submitted as an operation run, `plex.artists.audit` reports the number of tracks
read from Plex, even when Plex gives no total. Pause or Cancel asks the reader to
stop between requests. Continue can read the catalog again. An unanswered request
may still have to time out. Use `operations.runs.get` for the latest count and wait.

Plex files tracks under artist items by their album-artist tag, and its online agent can rename an
item (an item titled "JAŸ-Z" while its files are tagged "Jay‐Z") or file another act's tracks under
one ("Dan O'Day" holding Alan O’Day's "Undercover Angel"). `plex.sync` reported these
(`plex_artist_mismatch`); these operations classify every artist item and repair what Plex can
repair without touching a file. ([How it works](../business-logic/plex-synchronization.md#plex-artist-repair-0762).)

**`plex.artists.audit`** reads the artist catalog (the artist-name model's Plex read), the track
catalog (`GET /library/sections/{id}/all?type=10` with only the rating keys and file paths, one
page of 2,000 at a time), the inventory and the artist-name model, and caches them for ten
minutes (`refresh: true` reads again). Arguments: `classes` (default `title_differs`,
`unrelated`, `mixed`, `duplicate_items`; also `ok`, `unknown_tracks`, `empty`), `query` (a title or
canonical spelling, or a part of one; since 0.9.10 case, accents, punctuation, a leading "The" and
`&` or "and" make no difference), `rating_keys` (1-1,000, any class), `repairable_only`, `limit` (1-500),
`offset`, `report` (every selected item to `<data>/reports/plex-artists-<UTC>-<id>.jsonl`: a
`header`, one `item` line each, a `summary`).

**A check of a name or of a few items** (0.9.11; `query` or `rating_keys`) reads much less: the
artist list, the tracks of the items with this name, their files, and what research found for
their artists. Its answer for these items is the whole check's.

- For a name it also asks Plex which items hold files of this artist, one request for each folder
  (four at a time), so an album filed under another artist is found too.
- `sources.whole_library` is `false`, and `summary` counts only the items that were read.
- A name that reaches too far (such as a single letter) is answered by a check of everything.
- The repair and merge previews read the same way.

On a large library the check of everything reads for minutes. Submit it with `operations.runs.submit`: the
run counts the library's songs over the whole check, says which step it is in, and ends within a
moment of `operations.runs.cancel`.

An item (illustrative, one identity):

```json
{"rating_key": "185471", "title": "JAŸ-Z", "guid": "plex://artist/5d07bbfc403c6402904a5cd8",
 "agent_matched": true, "album_count": 9, "class": "title_differs", "relation": "diacritics",
 "track_count": 54, "known_track_count": 54, "unknown_track_count": 0, "unknown_reasons": {},
 "identities": [{"identity_id": "k:jayz", "key": "jayz", "canonical": "Jay‐Z",
                 "canonical_source": "majority", "status": "ok", "musicbrainz_name": null,
                 "generic": false, "relation": "diacritics", "track_count": 54,
                 "tag_spellings": [{"value": "Jay‐Z", "tracks": 54}], "paths": ["D:\\Music\\..."]}],
 "home_identity_id": "k:jayz", "other_items": [],
 "plan": {"repairable": true, "remedy": "retitle",
          "steps": [{"kind": "retitle", "title": "Jay‐Z", "title_sort": null, "lock": true}],
          "blockers": [], "notes": [], "skipped_tracks": []},
 "repairable": true, "next_action": "plex.artists.repair.preview"}
```

`relation` (how the title names an identity, strongest first):

- `exact` (the canonical spelling);
- `spelling` (look-alikes, case, typography, "The", "&", spacing: Plex's ASCII "alt-J" for "alt‐J");
- `inverted` ("Simpson, Jessica");
- `diacritics` ("JAŸ-Z");
- `tag_spelling` (one of the tags' own spellings that is not the act's: a featured album-artist
  credit Plex mirrors);
- `featured`;
- `alias` (the local MusicBrainz alias graph);
- `joint` (the title and the credit share an act: "Lil Peep" for "Lil Peep & XXXTENTACION");
- `partial` ("Ella Mai" in a damaged "[muzmo.ru] Ella Mai" tag);
- `tags_inverted` (the tags write the title's name "Last, First");
- `none`.

Blocker codes: `nothing_to_repair`, `no_inventory_tracks`, `duplicate_items`,
`various_artists_container`, `generic_tags`, `title_is_alias`, `partial_name`, `tags_inverted_name`,
`title_is_musicbrainz_name`, `joint_credit`, `identity_needs_decision`, `unknown_tracks_present`,
`title_locked`, `no_home_identity`, `foreign_tracks_are_aliases`, `refile_disabled`,
`album_missing`, `canonical_has_lookalike`. Each comes with its message and, on the item, the
`next_action` that helps (`library.artist_names.audit`, `library.artist_names.unify.preview`,
`library.artist_names.overrides.set`, `plex.misfiled.list`, `library.scan`).

The result also has `summary` (`class_counts`, `track_counts`, `agent_matched_counts`,
`repairable_counts`, `remedy_counts`, `step_counts`, `refile_track_count`, `blocker_counts`,
`relation_counts`), `sources` (artists, agent matches, tracks, inventory files, identities,
settings, timings), `classes_explained`, `plex_effects` and `undo`.

`partly_known_count` says how many of the selected items (`total`) hold tracks that could not be
compared (`unknown_track_count` above 0). An `ok` item with such tracks agrees only as far as its
other tracks go; those come first among the `ok` items.

**`plex.artists.repair.preview` / `.execute`** take `rating_keys` (1-256 distinct) and, for
execute, the preview's `confirmation_id`. The preview reads each item again
(`GET /library/metadata/{ids}` with `title`, `titleSort`, `guid` and the `Field` locks; its
complete track membership from `allLeaves`, paged; the files' tags from the inventory) and
returns `items` (`rating_key`, `title`, `class`, `relation`, `before` (`title`, `title_sort`,
`guid`, `agent_matched`, `title_locked`, `title_sort_locked`), `track_count`,
`track_rating_keys`, `identities`, `plan`, `targets` (the items re-filed tracks are expected to
join)), `item_count`, `step_counts`, `refile_track_count`, `refused` (`not_found`,
`membership_unreadable`, `not_repairable` with `blockers`), `settings`, `plex_effects`, `undo`.
The confirmation binds every item's rating key, title, sort title, guid, locks, exact track rating
keys, class, steps and targets and the settings; any change refuses the execute ("Preview
again"), and nothing is sent.

The execute result: `batch_id`, `status` (`completed` when every item verified, else
`attention`), `items` (`operation_id`, `outcome` `verified`/`unverified`/`failed`, `steps_done`,
`verification`, `refiled_paths`), `outcome_counts`, `refiled_paths`, `next_actions` (a
`plex.sync.preview` of the re-filed files: their new album has no date or poster yet), `undo`.
Steps, in order:

| Step | Plex request | Verified by |
|---|---|---|
| `unmatch` | `PUT /library/metadata/{id}/unmatch` (re-read until the guid is local; otherwise the item fails and its title is not changed) | `agent_match_removed` |
| `retitle` | `PUT /library/sections/{s}/all?type=8&id={id}&title.value=…&title.locked=1` (and `titleSort.value`/`titleSort.locked` when the sort title changes), the title sent exactly | `title_set`, `title_lock_set`, `sort_title_set` |
| `refile` | per track `PUT /library/sections/{s}/all?type=10&id={track}&artist.title.value=…&album.title.value=…` (Plex's reparenting fields, as `plex.sync`) | `refiled` (each track under another item whose title names its tags' artist), `refiled_tracks_still_here` |

Every item also verifies that its other tracks stayed (`tracks_kept`, `missing_tracks`).

**`plex.artists.repair.undo`** takes `operation_id`: one item's repair, or a `batch_id` (every
repair of the batch). Per item: refused when the title changed since the repair; otherwise the
previous title with its lock (and sort title with its lock when the repair changed it) is set
again, a removed agent match is put back (`PUT /library/metadata/{id}/match?guid=…&name=…`, Plex
Web's Fix Match with the guid Plex reported before), and Plex is read again (`UNDONE` or
`UNDO_FAILED`, which can be retried). `can_retry: true` marks an item that Plex did not answer
for, refused or does not show yet: send the same Undo again. Re-filed tracks are not moved back
(`refiled_tracks_left` lists them with their previous album and artist rating keys).

The execute and its Undo wait for Plex after each item. Submit a large execute as an operation run
(`operations.runs.submit`): it reports each item and runs to its end once it started.

**`plex.artists.journal`** (`limit`, `rating_key`, `batch_id`) lists the operations of migration
`0065_plex_artist_repair_events` (`STARTED` with the before-state and plan, one `STEP` per Plex
change, `VERIFIED`/`UNVERIFIED`/`FAILED`, `UNDO_STARTED`, `UNDONE`/`UNDO_FAILED`), newest first,
with `interrupted_operation_ids`.

| Interface | Audit | Preview / execute / undo / journal |
|---|---|---|
| HTTP | `POST /v1/plex/artists/audit` | `POST /v1/plex/artists/repair/preview`, `/repair/execute`, `/repair/undo`, `POST /v1/plex/artists/journal` |
| MCP | `plex_artists_audit` | `plex_artists_repair_preview`, `_repair_execute`, `_repair_undo`, `plex_artists_journal` |
| CLI | `automation call plex.artists.audit` | `automation call plex.artists.repair.preview` (etc.) |

```bash
uv run beatneat automation call plex.artists.audit --input '{"repairable_only": true, "limit": 50}'
uv run beatneat automation call plex.artists.repair.preview --input '{"rating_keys": ["185471"]}'
```

`scripts/measure_plex_artists.py` runs the audit on an inventory database opened read-only and
the configured Plex server (GET requests, one at a time) and writes the report, the counts and a
pilot set (rating keys for the preview).

## Plex artist merges and sort titles

**`plex.artists.merge.preview` / `.execute`** merge the duplicate Plex artist items of an artist
(the audit's `duplicate_items`: two or more items titled for one identity, such as a local
"Alan O’Day" an unmatch left beside the agent-matched "Alan O’Day"). They take
`rating_keys` (1-256 distinct; any item of the artists to merge, of any class) and, for execute,
the preview's `confirmation_id`. ([The rules](../business-logic/plex-synchronization.md#plex-artist-merge-0763).)

The audit carries each duplicate item's plan (`merge`, `mergeable`; also on the items of
other classes titled for the same artist) and the summary's `merge` counts (`groups`, `items`,
`mergeable_groups`, `duplicates_to_merge`, `primary_retitles`, `blocker_counts`,
`refusal_counts`, `primary_reasons`); a mergeable duplicate's `next_action` is
`plex.artists.merge.preview`, else `library.artist_names.unify.preview` (tags still differ) or
`library.artist_names.audit`.

```json
{"identity_id": "k:alanoday", "canonical": "Alan O’Day",
 "member_rating_keys": ["249728", "310614"], "mergeable": true,
 "primary_rating_key": "249728", "primary_reason": "agent_canonical",
 "primary_reason_text": "the online agent's match, titled the canonical spelling",
 "duplicate_rating_keys": ["310614"], "refused": [], "blockers": [], "retitle": null, "notes": []}
```

The preview groups the named items by artist and reads every item titled for it again
(`GET /library/metadata/{ids}`: title, sort title, guid, field locks; each item's complete track
membership from `allLeaves`; the files' tags). It returns `groups` (`identity_id`, `canonical`,
`primary` and `duplicates` (each with `title`, `title_sort`, `guid`, `agent_matched`, the locks,
`track_count`, `track_rating_keys`, `album_rating_keys`), `primary_reason`, `refused_items`,
`retitle`, `notes`, `track_count`, `requested_rating_keys`), `group_count`, `duplicate_count`,
`retitle_count`, `track_count`, `refused` (`not_a_duplicate`, `membership_unreadable`, `new_item`
with `requested_rating_keys` and `new_rating_keys`: Plex added another item for the artist since the
audit; `not_mergeable` with `blockers` and `refused_items`), `settings`, `plex_effects`, `undo`
(`available: false`). Blocker codes: `identity_needs_decision`, `canonical_has_lookalike`,
`various_artists_container`, `titles_name_other_artists`, `no_duplicate`, `nothing_to_merge`;
an item's refusal codes: `distinct_agent_match`, `holds_other_artists`, `unknown_tracks_present`,
`tags_still_differ` (`plex_artist_merge_require_canonical_tags`).

The execute result: `batch_id`, `status`, `groups` (`identity_id`, `canonical`,
`primary_rating_key`, `merged_rating_keys`, `operation_id`, `outcome`
`verified`/`unverified`/`changed`/`failed`, `steps_done`, `verification` with `merge`
(`primary_present`, `primary_guid_unchanged`, `duplicates_remaining`, `track_count`,
`expected_track_count`, `missing_track_rating_keys`, `tracks_kept_rating_keys`) and, after a
retitle, `title`), `merged_count`, `changed_count`, `outcome_counts`, `undo`, `plex_effects`.

- `changed`: each artist is read once more just before its own merge (its items, their tracks and
  the items Plex added since the audit). One that is no longer what was confirmed is left out:
  nothing is sent or journaled for it, and the others go on.
- `failed` with `merge` in `steps_done`: the items are one now, and Plex refused the title. It
  counts in `merged_count`.

| Step | Plex request | Verified by |
|---|---|---|
| `merge` | `PUT /library/metadata/{primary}/merge?ids={duplicates}` (the request the artist-name unification sends) | the duplicates are gone, the primary keeps its guid and holds every track with its rating key |
| `retitle` (only when the primary holds another spelling) | as `plex.artists.repair`'s retitle | `title_set`, `title_lock_set`, `sort_title_set` |

Each artist is one operation of the artist repair journal (`kind: "merge"`, `artist_rating_key`
the primary): `STARTED` (the primary's and every duplicate's state and exact track rating keys,
the expected tracks, the plan, the settings) before the request, `STEP` per change, then
`VERIFIED`, `UNVERIFIED` or `FAILED`. A merge is not undone by the tool (Plex restores no merged
item): `plex.artists.repair.undo` returns `not_undoable` with the merged items, and
`plex.artists.journal` keeps them for a manual reversal.

| Interface | Preview / execute |
|---|---|
| HTTP | `POST /v1/plex/artists/merge/preview`, `POST /v1/plex/artists/merge/execute` |
| MCP | `plex_artists_merge_preview` (read-only), `plex_artists_merge_execute` (destructive) |
| CLI | `automation call plex.artists.merge.preview`, `automation call plex.artists.merge.execute` |

```bash
uv run beatneat automation call plex.artists.audit --input '{"classes": ["duplicate_items"], "limit": 50}'
uv run beatneat automation call plex.artists.merge.preview --input '{"rating_keys": ["310614"]}'
uv run beatneat automation call plex.artists.merge.execute --input '{"rating_keys": ["310614"], "confirmation_id": "<from the preview>"}'
```

**Sort titles.** Plex omits `titleSort` when the stored sort title equals the title. A preview's
absent `before.title_sort` is therefore the current title, and a retitle sends the sort title too
(so an item never goes on sorting as its previous title); the verification accepts an absent sort
title exactly when the sort title sent is the title and its lock is as sent
(`sort_title_omitted_equal_to_title`). An item an older retitle left sorting as its previous title
is listed again as repairable (class `ok`, one `retitle` step with the sort title). Undo restores
the previous title as the sort title when Plex showed none (`sort_title_restored`).

`scripts/measure_plex_artists.py` adds the merge counts to its summary (`merge`,
`merge_settings`) and writes every artist's plan with its items to `merges.jsonl`.

## The merge's canonical spelling

**The merge's spelling.** `plex.artists.merge.preview` (and the audit's merge plans) take the only
agent-matched item's title as the canonical spelling when the artist-name authority has none
(`plex_artist_merge_agent_match_canonical`, default on; see the
[rules](../business-logic/plex-synchronization.md#plex-artist-merge-agent-0765)). Each group, refusal, result and journal
entry reports `canonical_source` (`agent_matched_item`, or `plex`, `musicbrainz`, `majority`,
`user_override`); the plan's `notes` say which item; the audit summary's `merge` counts
`canonical_sources`; the preview's `settings` (bound into the confirmation) add the setting.

<a id="plex-artist-merge-multi"></a>

**Two or more agent matches.** When two or more of an artist's items are agent-matched
under different spellings, `plex_artist_merge_multi_match_spelling` decides
([rules](../business-logic/plex-synchronization.md#plex-artist-merge-multi-0768)): `musicbrainz` (default; the title that
matches the artist's stored MusicBrainz name, `canonical_source` `musicbrainz_name`),
`most_tracks` (the agent-matched item with the most of the artist's tracks) or `review`. A group
left for review is refused `identity_needs_decision` with `spelling_review`:

```json
{"identity_id": "k:5thdimension", "reason": "not_mergeable", "canonical": null,
 "canonical_source": null,
 "blockers": [{"code": "identity_needs_decision", "message": "..."}],
 "spelling_review": {"code": "musicbrainz_agrees_with_none", "message": "..."}}
```

The setting is read and changed like any other: HTTP `PATCH /v1/settings` with
`{"changes": {"plex_artist_merge_multi_match_spelling": "most_tracks"}}`, MCP
`settings_update({"changes": {"plex_artist_merge_multi_match_spelling": "review"}})`, CLI
`beatneat automation call settings.update --input-file spelling.json` with
`{"changes": {"plex_artist_merge_multi_match_spelling": "musicbrainz"}}`.
`scripts/measure_plex_artists.py` (read-only) writes `merge_spelling_choices` (per choice
`mergeable_groups`, `merged_by_rule`, `canonical_sources`, `spelling_review_reasons`).

## Agent matches of same-named acts

**Plex agent matches of same-named acts.** `plex.artists.agent_mismatch.audit` (read-only; HTTP
`POST /v1/plex/artists/agent-mismatch/audit`, MCP `plex_artists_agent_mismatch_audit`;
`rating_keys`, `names`, or a page `offset`/`limit` of agent-matched artists; `tag_reads` 1-50;
`verdicts`) reads each artist's agent guid and external ids (`includeGuids`: the match's `mbid://`)
and up to `tag_reads` files' MusicBrainz artist ids ("MusicBrainz Album Artist Id", else
"MusicBrainz Artist Id"). It returns items with `agent_musicbrainz_ids`, `files_musicbrainz_id`,
`files_musicbrainz_ids`, `verdict`, `reasons`, `files_read`, `sample_paths`, `next_step`.

The fix:

- `plex.artists.agent_mismatch.preview` (`rating_keys`, `guids`) plans each mismatch's fix under
  `plex_agent_mismatch_fix` with Plex's Fix Match `candidates` (`verified` when a candidate carries
  the files' MusicBrainz id);
- `.execute` journals (`plex_agent_match_events`: the guid, title and MusicBrainz ids the artist
  had), unmatches or matches (`target_guid`), reads back (`FIXED`, `UNVERIFIED`, `FAILED`);
- `.undo` (`fix_ids` or `run_id`) matches the former guid again;
- `.journal` lists the journal.

Media files are never touched. A Plex agent match whose external ids name no MusicBrainz id cannot
be compared (`agent_ids_unknown`).

## Agent-match overrides and the files' wrong ids

**Agent-match override and the files' wrong ids.**

- **The override.** `plex.artists.agent_mismatch.preview` with `guids` plans the chosen entry
  whatever the verdict under `plex_agent_match_reviewer_override` = `with_confirmation` (the plan's
  `overrides_verdict`; the confirmation id binds it; an override is verified by the chosen guid or
  MusicBrainz id only).
- **The identity check.** Under `plex_agent_match_identity_check` = `weigh` each candidate's
  `identity` (`supported`, `neutral`, `contradicted`, `name_differs`; its `terms_found`,
  `years_inside`, `years_outside`, `score`, `reasons`) weighs MusicBrainz's profile of the entry
  (name, disambiguation, country, areas, active years: one cached artist lookup through the shared
  MusicBrainz client) against the artist's title, its files' folders, album / album artist / genre
  tags and dates. A pick named otherwise is refused (`name_differs`), and a refused preview and a
  targeted `audit` (`rating_keys` or `names`) report `identity_doubt` (`current`, `better`,
  `candidate_guid`, `next_step`: the guids preview).
- **The files' ids.** Under `plex_agent_match_file_ids` = `offer_rewrite` the plan's `file_ids`
  (`target_musicbrainz_id`, `replaced_musicbrainz_ids`, `files_read`, `count`, `contradicting` (each
  `path`, `album_artist_ids`, `artist_ids`, `contradicting_ids`), `contradicting_ids`, `next_step`)
  names `plex.artists.agent_mismatch.file_ids.preview` (`paths`, `from_musicbrainz_ids`,
  `to_musicbrainz_id`).

The files' ids rewrite:

- each "MusicBrainz Album Artist Id" / "MusicBrainz Artist Id" value among the wrong ids becomes the
  chosen one (other ids keep their order; every other value is the file's own; the path is kept;
  `not_carrying` files are skipped);
- `.execute` writes it like a release-identity repair (one `release-ids` decision per file, journal,
  verified backup, isolation of a failing file);
- `.undo` restores the files with the result's `undo.operation_id`.

Example: two bands share a name; files of one carry the other's MusicBrainz id, and the entry whose
profile names the library's band (its disambiguation, members and years) is `supported`.

## An artist's albums from the catalog

Plex's `/library/metadata/{artist}/children` lists only the artist's "Albums" hub: the albums Plex
classifies with a Subformat ("Compilation"; live albums) sit under other hubs and are left out.
Every reader of an artist's albums reads the section listing filtered by the artist
(`PlexClient.list_albums_of_artist`, `GET /library/sections/{key}/all?type=9&artist.id={artist}`),
which fails closed when Plex returns another artist's album; `list_artist_albums` is removed and
nothing reads an artist's `/children`.

- **Album split check** (`plex.sync.execute`, Full Auto's Plex lanes, the unification's `plex_sync`
  and `plex_album_splits`): the same-folder pass looks for the title among all of the artist's
  albums, so a split whose containers Plex filed as compilations (as it files some
  `tv.plex.agents.none` containers of reparenting edits) is found and, when provably the
  operation's own, merged. When Plex does not return the artist's albums the folder is listed in
  `album_consolidation_remaining` with `reason` `albums_unreadable`, `containers` `[]` and `own`
  false (counted in `album_consolidation_remaining_count`), never taken as a folder without a
  split. The check needs the library key (`album_consolidation_checked` false without it).
- **Plex artist merges** of `library.artist_names.unify.execute`: see [Plex artist
  merges](tags-names-and-identifiers.md#artist-names). A duplicate's albums are the catalog's (journal `albums`, each
  `listed: true`); `unlisted_album_shells` is gone; a duplicate whose tracks point at an album the
  catalog does not list under it is refused:

```json
{"rating_key": "272586", "title": "AC⁄DC", "reason": "albums_not_in_catalog",
 "message": "1 album(s) of this Plex artist's tracks are not in the library catalog's albums of the artist; Plex changed it while it was read, so it is not merged now.",
 "albums": [{"rating_key": "902", "title": "Back in Black"}]}
```

**Why the catalog listing.** An artist's `/children` leaves out the albums Plex marks with the
Subformat "Compilation" (and Plex can add or drop that mark later), while the section listing
filtered by the artist lists every album; for a Various Artists item the filtered listing can hold
twice as many albums as `/children`, at the same cost.

<a id="plex-playlist-entries-follow-moved-files-0745"></a>
## Playlist entries follow moved files

A static Plex playlist entry points at one metadata item (`ratingKey`), and Plex creates a new item
whenever a file's path changes. When a write renames a file, a lossless conversion replaces it or a
duplicate copy is removed, Plex's next scan finds the old path missing and, with *Empty trash
automatically after every scan* (Plex's default), deletes the old item. Plex then drops every
playlist entry of that item unless another item has the same agent guid (`plex://track/...`), in
which case it relinks the same `playlistItemID` to that item. Without the carry below, every write
that renames a file and every duplicate removal would drop curated playlist entries.

**Capture.** Every file-moving operation runs its move inside one capture scope
(`automation/plex_playlist_operations.PlexPlaylistOperations.scope`). Before the first file moves it
reads the static audio playlists once (`GET /playlists?playlistType=audio`, then each playlist's
items in pages of 500) and journals one `CAPTURED` carry per entry of an item whose file is about to
move: playlist, position, entry id, rating key, guid and up to 8 neighbouring entry ids on each
side. Full Auto defers the read until its first rename or replacement; an in-place write captures
nothing (its Plex item does not change).

A nested operation (Full Auto's Apply, auto-deduplicate's removals) records its moves in the
enclosing scope, so a batch reads the playlists once. When the playlists cannot be read the file
operation still runs and `playlist_carry.status` is `capture_failed`.

**Successor.** As each file moves the scope journals `RETARGETED` with its successor: the written or
renamed file (also for a case-only rename, which is a new path on the NAS), the FLAC of a replaced
original, the kept copy of a removed duplicate (`duplicates.recycle.execute`'s `playlist_successor`,
by default the group's best remaining copy by keep score; auto-deduplicate's kept file;
`library.delete.execute`'s `successor_paths`), or the restored path of an Undo. An open carry whose
successor moves again before Plex indexed it follows the new path. Files that did not move are
`ABANDONED`; a removed file without a named successor stays open as `needs_successor`.

**Carry.** A carry runs as soon as Plex knows the successor's path (`file=` lookup, no catalog
paging): at the end of the operation for a kept duplicate Plex already indexed, otherwise in the
`plex.sync.execute` that discovers the new file (Full Auto's and Apply's automatic Plex lanes
included), or through `plex.playlists.carry.execute`. For each playlist, in captured order:

| Plan | When | Plex change |
|---|---|---|
| `already_present` | The playlist already holds the successor (no second copy; the first stays). | none |
| `relinked_by_plex` | The entry's `playlistItemID` now points at another item (Plex's same-guid relink). | none |
| `replace_in_place` | Plex has not purged the old item yet; its entry is still listed. | add the successor, move it after the stale entry, remove the stale entry |
| `insert` | The entry is gone. | add the successor and move it after the nearest surviving earlier neighbour (or before the nearest later one; first position when it was first; appended when no neighbour survives) |

A neighbour that was itself carried counts under its new entry id, so entries that moved together
keep their order. A carry never runs while the moved file is still at its old path, and a moved
file's own old item is never accepted as its successor. Each change is re-read and verified
(`outcome.verified`, `outcome.position`); carries run one at a time per process. The result's
`playlist_carry` gives `status` (`captured`, `no_entries`, `capture_failed`, `disabled`,
`not_configured`), `captured_count`, `chained_count`, `playlists`, `abandoned_count`,
`needs_successor_count`, `carried_count`, `waiting_for_plex_count`, `failed_count` and the carried
items.

**Journal.** `plex_playlist_carry_events` (migration `0062_plex_playlist_carry_events`) is
append-only: `CAPTURED` -> `RETARGETED`* -> `CARRIED`, with retryable `FAILED` and terminal
`ABANDONED`; the insert trigger enforces the transitions of
`db/plex_playlist_carry_repository.TRANSITIONS` and refuses `CARRIED` without a successor. A
downgrade refuses while carries are recorded.

**Manual runs.** `plex.playlists.carry.list` (`states`: any of `CAPTURED`, `RETARGETED`, `CARRIED`,
`FAILED`, `ABANDONED`; `limit` 1-5,000) lists open carries with their label and the most recent
ones. `plex.playlists.carry.preview` takes `carry_ids` (default every open carry, at most 1,000),
`successors` (removed source path -> an existing other file) and `dismiss` (carry ids to close), and
returns the plan and `confirmation_id`; `plex.playlists.carry.execute` takes the same arguments plus
`confirmation_id` and refuses a changed plan. A successor not in Plex yet is journaled `FAILED`
(`waiting_for_plex`); synchronize it (`plex.sync.execute`) and run again. `plex.playlists.snapshot`
writes the report described above, as a safety net before large batches.

| Interface | Snapshot | List | Preview / execute |
|---|---|---|---|
| HTTP | `POST /v1/plex/playlists/snapshot` | `POST /v1/plex/playlists/carry/list` | `POST /v1/plex/playlists/carry/preview`, `/execute` (400 without `confirmation_id`) |
| MCP | `plex_playlists_snapshot` | `plex_playlists_carry_list` | `plex_playlists_carry_preview`, `plex_playlists_carry_execute` |
| CLI | `automation call plex.playlists.snapshot` | `automation call plex.playlists.carry.list` | `automation call plex.playlists.carry.preview` / `.execute` |

The setting `plex_playlist_carry` (Settings > Plex and media servers > Sync > Playlists, default on) turns capture
and carry off. Smart playlists are rules and are never edited; media files are never touched.

```bash
uv run beatneat automation call plex.playlists.snapshot --input '{}'
uv run beatneat automation call plex.playlists.carry.list --input '{"states": ["FAILED"]}'
uv run beatneat automation call plex.playlists.carry.preview --input '{"successors": {"D:\\Music\\a-Copy(1).mp3": "D:\\Music\\a.mp3"}}'
uv run beatneat automation call library.delete.execute --input '{"paths": ["D:\\Music\\a-Copy(1).mp3"], "confirmation_id": "<preview id>", "successor_paths": {"D:\\Music\\a-Copy(1).mp3": "D:\\Music\\a.mp3"}}'
```

## Plex ratings and plays follow renamed files

Plex keys a listener's rating, play count, last-played time and skips by the item's guid, so a
renamed or moved file's new item keeps them only when Plex matches it to the same `plex://` guid; a
`local://` item, or one matched to another guid, starts empty, and the old item's collections and
labels (tags of the item itself) never follow. With `plex_rename_user_data_carry` = `carry`
(Settings > Plex and media servers > Sync > Ratings and plays, the default) every rename gives them to the new item
(`automation/rename_user_data.py`):

- **Capture.** The playlist carry's scope (above) records, before each file moves, its Plex item and
  that item's user data:
  - the item: its cached path identity, read back by rating key, when Plex synchronized or compared
    it within 30 days; otherwise its exact path, one `file=` query per folder for the scope's files
    there, kept for the scope's later captures;
  - the user data (`read_user_data`): `userRating`, `viewCount`, `lastViewedAt`, `skipCount`,
    collections, labels, moods, genres and which tag fields are user-edited.

  A file whose item holds no rating, plays or user-added tags records nothing. One
  `rename_user_data_events` entry per file (migration 0088, append-only): `STARTED` (what the item
  held) -> `MOVED` (`successor_path`) or `ABANDONED` (the file did not move).

  Full Auto and the other nested operations capture only the files they are about to move. Removals
  record nothing (`library.delete`, the duplicate recycles; the duplicates removal carries user data
  itself, `duplicate_user_data_events`). A file renamed again before its carry ran takes the earlier
  entry's data along (the earlier entry ends `NOT_NEEDED`, `superseded_by` the new one). A refused
  Plex read never blocks the rename: the scope's summary says `playlist_carry.user_data.status` =
  `capture_failed`.
- **Carry.** `plex.sync.execute` (every automatic Plex step included) carries the open entries whose
  successor it verified, beside the playlist carry (`rename_user_data` in its result):
  `domain/plex_user_data.plan_plex_carry` with the duplicates' defaults (`prefer_kept` rating, `add`
  plays unless the guid is shared, `user_added` tags), applied with `/:/rate`, one `/:/scrobble` per
  play (at most 1,000) and the section edit for tags, read back and journaled `CARRIED`, `PARTIAL`,
  `FAILED` (a later sync tries again) or `NOT_NEEDED` (nothing to add: the same guid or the same
  item).
- **Results.** A rename's `playlist_carry` names the recorded files under `user_data` (`status`
  `recorded`, `recorded_count`, `moved_count`, `abandoned_count`, `superseded_count`, `carry_ids`).

| Operation | Arguments | Result |
|---|---|---|
| `plex.renames.user_data.list` (read-only) | `states`, `run_id`, `limit` | `open` (`waiting` for Plex, `failed`), `entries`, `runs` |
| `plex.renames.user_data.carry.preview` (read-only) | `carry_ids` (default every open entry, at most 1,000) | `plan` (successor, whether it exists, what was recorded), `confirmation_id` |
| `plex.renames.user_data.carry.execute` | `confirmation_id`, `carry_ids` | per entry `CARRIED`, `PARTIAL`, `FAILED`, `NOT_NEEDED` or `waiting_for_plex` |
| `plex.renames.user_data.undo` | `operation_id` (a run id or one carry id) | per entry `UNDONE` or `UNDO_FAILED` |

The undo follows the duplicates' rules: the rating goes back when the item still has the carried
one, the play count is set back with `/:/unscrobble` and one `/:/scrobble` per play of its own, and
the added tags are removed with the field's lock as it was. HTTP: `POST
/v1/plex/renames/user-data/list`, `/carry/preview`, `/carry/execute`, `/undo`; MCP:
`plex_renames_user_data_list`, `plex_renames_user_data_carry_preview`,
`plex_renames_user_data_carry_execute`, `plex_renames_user_data_undo`. Under `off` nothing is
recorded or carried by itself; open entries wait and the manual carry still runs them. Media files
are never touched.

```bash
uv run beatneat automation call plex.renames.user_data.list --input '{"states": ["MOVED"]}'
uv run beatneat automation call plex.renames.user_data.undo --input '{"operation_id": "<run id>"}'
```

## Rescans of the folders removed copies left

A removal's Plex step synchronizes the kept copies, and that sync scans only folders holding a
kept copy. Without a rescan of the folders the removed copies left, Plex would keep listing them
(their album containers still counting the tracks, the files missing, nothing marked deleted), even
with Plex's "Empty trash automatically after every scan" on. Every removal therefore rescans those
folders once and verifies the result.

Every removal rescans the folders of the removed copies once and verifies Plex:

| Operation | What it rescans | Reported as |
|---|---|---|
| `library.duplicates.remove.execute` (with `synchronize_plex`) | after the kept copies' sync, each folder a removed copy left that the sync did not scan (a removed copy beside its kept copy is covered: `covered_by_sync`) | `plex_rescan` |
| `library.duplicates.remove.batches.execute` (with `synchronize_plex`) | once after the last batch, every removed copy's folder of the whole run (deduplicated across batches; the batches do not rescan on their own) | `plex_rescan` of the run |
| `library.delete.execute` (Plex enabled) | each folder the removed files left | `plex_rescan` |
| `library.recovery.restore.execute` (with `synchronize_plex`) | the restored copies' folders, before the paced resync, so it finds them indexed | `plex_rescan` (`kind` `restored`) |
| `library.duplicates.restore` and `duplicates.restore` (Plex enabled) | the restored copies' folders; they wait at most a moment | `plex_rescan` (`status` `requested`) and `plex_songs` |
| `library.recovery.restore.undo.execute` (with `synchronize_plex`) | the folders the songs left again | `plex_rescan` (`kind` `removed`) |

Each folder is scanned once, through the same Plex request coordinator as the sync's targeted scans
(`GET /library/sections/<library>/refresh?path=`):

- a folder inside another scanned folder is covered;
- a folder that no longer exists is scanned through its nearest existing parent inside the library
  roots;
- when Plex rejects a folder scan, one full music-library scan covers the rest
  (`library_scan_fallback`). This fallback does not apply to reviewed Sync to Plex changes.

The wait for Plex's scan uses the sync's settings (`plex_scan_wait_max_seconds`,
`plex_scan_end_on_activity`) and ends early once every path converged. Then Plex is asked for each
path (exact path, no catalog pass). The `status` is:

- `verified` when Plex lists no removed path (or every restored one);
- otherwise `unverified` with `still_listed` (or `not_listed`; the first 50, the count in
  `still_listed_count` / `not_listed_count`), a `note` (with Plex's empty-trash setting off Plex
  keeps a removed file's item, shown unavailable, until its trash is emptied) and a `retry`
  (`plex.check`, or `plex.check.resync.preview` for restored files);
- `unavailable` when Plex is not configured;
- `failed` when a request failed;
- `cancelled`.

The removal or restore stands whatever Plex answers. Other fields: `kind`, `origin`, `path_count`,
`folder_count`, `scanned` (the Plex folders), `scan_count`, `covered_by_sync`, `unmapped`, `failed`,
`elapsed_seconds`, `operation_id` (the workflow activity history's `plex_sync` events).

Every restore ends with the songs' own values in Plex: see `plex_songs` in
[Duplicates](duplicates.md).

**[Automation](../automation.md)** · Previous: [Tags, names and identifiers](tags-names-and-identifiers.md) · Next: [Playback and track links](playback-and-track-links.md)
