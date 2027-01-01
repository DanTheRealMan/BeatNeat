# Plex

## Preparing a comparison after writes

The portable v118 value `plex_sync_mode=prepare` starts a journal cursor when saved.
`db/plex_preparation.py` follows verified song events from the shared media receipt reader,
including individual commits in stopped batches. It reconciles moves and Undo with inventory.
`automation/plex_preparation.py` requests display-only comparisons in parts. The outer write
handler and the desktop worker share the cursor. A checkpoint holds path reminders and file
facts, never a confirmation. Home opens a fresh exact track comparison. Prepared changes
start unticked, including changes found in later parts. Sync to Plex checks the chosen
rows again before asking and only verified matches leave the list.

**[Developer reference](../developer-reference.md)** · Previous: [Duplicates](duplicates.md) · Next: [Library audits](library-audits.md)

`application/plex_integration.py` and the `automation/plex_*` modules compare, synchronize, check,
regroup and repair Plex items through Plex's HTTP API, with journals for every repair. Tests use
fake transports only.

## Mood axes in playlist recipes

`domain/plex_playlist_recipe.py` validates the shared rule input. The optional
`energy_range` and `valence_range` fields serialize only when present, preserving the
stored bytes of earlier recipes and their exact confirmation checks. Named bands use confirmed
values. `Unknown` matches a missing confirmed axis, including tracks with no observation.
Numeric ranges query existing source-bound observations for the active model profile.
`mood_playlist_include_low_confidence` defaults to true. False requires a Review-confirmed band
on each ranged axis. The effective policy is part of the preview.
The [band cutoffs](../user-guide/plex.md#rule-based-plex-playlists) are the calibrated score splits
in `audio/mood_profile.py`. `application/plex_playlist_selection.py` returns current membership
and counts eligible missing facts. The shared Preview binds those counts and the proposed order.

## Ordering playlist recipes by key and Energy

`PlaylistRule.order` defaults to `as_listed`. Its serializer omits that default so existing recipe
bytes and confirmations survive. The opt-in query reads BPM, key and current, source-bound model
Energy in the same statement as membership. Energy requires at least 80% model confidence.

`domain/playlist_order.py` starts with the first complete track. It maintains candidate ranks by
tempo and Energy for each Camelot key. At each step it compares the closest ranks for compatible
keys when available, then uses the largest of the relative tempo jump and absolute model score
jump to choose the next track. Original position breaks ties. Missing inputs retain the original
tail order. The Plex preview includes all proposed tracks and a separate skipped list. The
existing confirmation and journal bind the resulting proposal and restore the prior Plex order.

## Arranging a playlist

`domain/playlist_arrange.py` holds the rules to remove repeats, shuffle and spread a playlist of any
program. It is pure and names songs by their place in the list, so a repeated song stays two
entries. `arrange_playlist` returns the new order, the places that leave, the fewest moves and
the spacing before and after.

- **Repeats:** the first place of a song stays, or the last one. A pinned place never leaves.
- **Shuffle:** `random_playlist_order` draws each song's place from the seed and its Library
  number. Saved recipes use the same function, so songs that come or go leave the other songs in order.
- **Spread:** with *n* songs and *c* groups of the largest size *m*, the largest distance is
  `(n - c) // (m - 1)`. Each place takes the free group that has waited longest. The rule on
  tight levels in `_Line.fill` keeps the end of the list possible, so without pins the wanted
  distance is always reached.
- **A group with more than half of the songs:** the others part it into the shortest runs. Around
  pins as few of its songs as possible stand side by side.
- **An order that is good already stays,** for every seed. That is one with the wanted distance, or
  with the shortest runs when one group holds more than half of the songs.
- **Pins:** they can make the distance impossible. The distances the slider can want are tried
  from the wanted one down, so more strength never reaches less of what it wants. Then
  exchanges of two songs part the closest ones that are left. `after` reports what the order
  reached. The very best order can be a little better.
- **Guests:** a song moves away from another with the same guest when the groups stay as far apart.
- **Cost:** the work grows about like *n log n*, and `_LOOKS` limits the exchanges. The review's
  lists of 10,000 songs took under half a second each.

`fewest_moves` keeps the longest run that is in order already. The same input and seed must give
the same order on every computer: `tests/unit/domain/test_playlist_arrange.py` holds one written
down.

### Sources, writers and answers

`application/playlist_contract.py` holds what the parts agree on, and
`application/playlist_arranger.py` stands between them. A source reads the playlists of one
program, a writer changes them, and the page sees only the JSON documents.

- **Entries, not songs:** pins, orders, repeats, the picture and Undo name an entry of one
  reading. Its `digest` says whether the entry IDs still hold. After a change,
  `WriteResult.entries` lists the new ones in the same order.
- **Blocks:** `BLOCKS` holds why a playlist can't change now, what helps, and whether an ordinary
  copy can be arranged instead.
- **One answer per playlist:** each has its own preview, single-use confirmation, change and
  result. An error or Stop in one leaves the others alone. After an error the writer's journal
  decides whether anything was written.
- **The confirmed order is written:** Apply reads the playlist again and compares its digest and
  the writer's plan. It never calculates a new order.

### The page

`PlaylistsPage` (`ui/playlists_page.py`) is **Playlists** in Tools: Arrange, Build and History.

- **It calculates only the picture.** One `read` gives every song and what it can be spread by.
  Each switch then runs `arrange_playlist` in this window, off its thread
  (`ui/playlist_arrange_model.py`). The preview is asked before Apply. When its counts differ from
  the picture, the page shows the new order and asks for another click.
- **It writes nothing itself.** `PlaylistClient` (`ui/playlist_arrange_client.py`) calls
  `library.playlists.arrange.*` and `.export.*`, in a read-only window as jobs of the server.
- **Words of the writer:** a result shows `message` and `help` as they come, and only the `choices`
  that are given. The page says "Nothing was changed" only for a row without open choices.
- **`steps` is not shown:** for a refill it counts songs.
- **An unfinished change comes first:** on opening the page reads `arrange.history` before it reads
  the list, so a slow Plex doesn't hide it. A decision doesn't wait for the list.
- **A refill** (`method` is `refill`) adds the request to leave the playlist alone.
- **Build** is `PlexPlaylistsDialog`, made when it is first shown (`PlaylistsPage.build`).
- **Old names:** `TOOL_ALIASES` opens `plex_playlists` on Build and `plex_playlist_repeats` on Arrange
  with **Remove repeats** turned on.
- Tests: `tests/ui/test_v0911_playlists_page.py`, `..._playlist_picture.py`, `..._playlist_copies.py`
  and `..._playlists_wiring.py`, against `tests/fake_playlists.py`.

Around them:

- `application/playlist_sources.py` reads Plex and the playlist files, and looks up genre, decade
  and mood. The list of files is that of the last check for playlist files.
- `automation/playlist_arrange_operations.py` holds the operations. `playlist_writers` names the
  writer of each program: Plex and the playlist files.
- `db/m3u_previews.SavedArrangements` keeps the confirmations for an hour. A writer uses one up
  with `claim(session)` in the transaction of the change's first record.
- The arranger takes the right to write for one playlist at a time (`playlist_writer`), so other
  playlist work gets its turn in between.

`application/playlist_file_writer.py` writes playlist files. It uses the journal of the saved
rules' files (`PlaylistFileTransactions`), where `purpose` tells them apart:

- **Order:** `domain/playlist_files.reorder_playlist` moves each entry with its comment lines. The
  line numbers are the entry IDs.
- **One change at a time:** `open_playlist_file_change` asks every journal that can hold a playlist
  file. A Rename, conversion, removal, catch-up or Kodi repair that isn't finished blocks ours, and
  ours blocks theirs.
- **Older Undos wait:** they find their lines by number. After a new order they refuse. Undoing the
  order puts the exact bytes back, and they work again.
- **After a crash** the start-up recovery ends with the old file or the new one. A file that
  another program saved in the middle of a change stays as it is. The change ends as `ABORTED` (an
  Undo as `UNDO_ABORTED`) with `other_version` in its details, so the file is free again.

`tests/fake_playlists.py` has a source, a writer and a server in memory. `sample_server()` shows
every kind of playlist and block.

### The Plex writer

At every moment one playlist in Plex, which the journal names, holds all songs. A copy goes only when
the playlist was read back and holds everything that belongs in it. Six modules share the work:

- `application/plex_playlist_refill.py` sends the commands. Each one that changes the playlist is
  announced to the journal first. An answer that got lost is settled by reading the playlist again.
  Anything unexpected ends with `PlaylistDiffers`.
- `db/plex_arrange_journal.py` keeps a change in `plex_playlist_recipe_events`, with the source
  `arrange`. The first transaction holds the old and the new order. An event only goes in behind the
  last one this program saw, so two programs can't work on one change.
- `automation/plex_arrange_state.py` puts the events of a change together. Every event carries the
  facts that hold from there on, so the newest one alone gives the sentence in the history.
- `automation/plex_playlist_arrange.py` chooses the way and decides what may happen after a stop.
- `automation/plex_playlist_hold.py` says whether a playlist may be written now. Everything that
  writes one asks it right before: rules, M3U imports, repeats, the repair after removed duplicates,
  the songs of moved files, and every Undo. A new writer must ask it too.
- `automation/plex_arrange_look.py` says what became of a playlist when a command could still come
  after its change had ended.

What a stop leaves:

| It stopped | Plex holds | Continue | Put back |
|---|---|---|---|
| Before the first command | The old order | Starts the change | Closes the change |
| While copying | The old order, part of a copy | Makes another copy | Removes the copies it knows |
| At the emptying, before Plex finished it | The old order or a part of it, and the copy | Refused for 30 minutes, then empties again | Refused for 30 minutes, then as below |
| After emptying, or while filling | The first songs of the new order, and the copy | Adds the rest | Empties and fills from the old order |
| Between single steps | Every song, partly moved | Goes on from there | Moves them back |
| Before the copy was removed | The new order, and the copy | Removes the copy | Brings the old order back |

- **At a start** only changes that never announced a command are closed. That needs no Plex.
- **Unchanged** means that no command to the playlist was announced, or that every old entry stands in
  its place and no emptying is on its way (`Run.on_its_way`, `LATE`).
- **Its own playlists:** a copy or trial is removed only by its number, with the same name and songs
  as BeatNeat left it. A new copy is complete before an older one goes. When the number never
  arrived, the message names the playlist instead.
- **The trial** belongs to the change that needs it. Only an answer of Plex decides, for that server
  and version. "I can't do that" (`says_no`: most 4xx answers and 501) is a no. Other errors and
  timeouts decide nothing, also when they hit the songs that the trial adds (`_no_trouble`).
- **How long a late command may come** (`LATE`) is measured by the time the computer has been
  running and awake (`uptime`, `wait_until`). The clock is only for the text. After a restart, the
  time since then counts. On another computer, the time since its first look. Both are noted in the
  journal (`counted`), so many short calls get to the end too.
- **When only the time ended the wait,** nobody saw the end of the emptying. A change that closes as
  unchanged then leaves its copy and names it.
- **A step without an answer** is noted with what it does: the pages of songs and the single
  entries (`facts.sent`, after a new start `facts.late`). When the change ends before the step is
  seen or its time is over, its last event has `late`, and the phase `held` before it has the rows
  of the playlist at that moment.
- **The hold** then keeps every writer from this playlist until a look has compared it with those
  rows. A look comes when the time is over, or when the playlist shows exactly the only open step
  (`arrived`). A song that somebody else added is no sign of that.
- **The look** is an entry of its own with the source `arrange_look`, because nothing may follow the
  last event of a closed change. `event` says which end of the change it belongs to.
- **Putting it right:** Undo takes a playlist that only a late step changed (`came_late`). For a
  change that was put back or kept, `put_back` begins a new change with the same old order (`_anew`).
  It only does so while the playlist is as the look found it (`_newer`).
- **A late page** adds songs that are there already. BeatNeat knows it as its own when the songs stand
  there as it sent them (`Run.too_much`), and takes them out on the way back. One song alone may be
  somebody else's, so it stays until a look has told of it.
- **Songs that Plex refuses** are kept for each way (`Run.known`), so Put back tries again what
  Continue had to leave out. Those that a trial finds never leave the playlist (`Run.fixed`).
- **Continue** compares the playlist with what BeatNeat's own steps can have left. For single steps
  these are the orders between the last checked step and the last announced one.
- **The server** is known by its machine identifier, not by its address.
- **Older tools:** a recipe or repeat Undo compares the entry numbers. After a refill it refuses and
  sends nothing.

The tests use the real client with `tests/fake_plex_server.py`, which breaks off before, at and after
every request, loses or delays answers, and changes the playlist in between:

- `test_plex_playlist_arrange.py`: every request of every way.
- `test_plex_playlist_arrange_faults.py` and `test_plex_playlist_arrange_late.py`: one test for each
  fault a review found.
- `test_plex_playlist_arrange_look.py`: what a late step did, and the way on.
- `test_plex_playlist_hold.py`: every other writer waits.
- `test_plex_playlist_arrange_rounds.py`: 300 random rounds with a fixed seed, often with a second
  change while a step is open. After a change to the writer, run other seeds too.

## Playlist files for other programs

`application/playlist_export.py` turns a playlist into M3U8, M3U, PLS, XSPF or CSV bytes, and
`reads_in_order` checks them. `application/playlist_copies.py` writes them:

- **An export** has no journal. It is written beside its place and gets its name in one step.
- **A copy for Kodi or Navidrome** goes through the journal, so it has an Undo and stands in
  `library.playlists.arrange.changes`. Its owner is the program, the device and the playlist.

A spelling names each file as the other program does: `mapped_paths` for Kodi's folder mappings,
`beside_the_playlist` for a file inside the music folder.

A song the file can't name is left out and listed with its place and reason. M3U uses the
Windows-1252 letters that older players expect. For Navidrome, write the M3U8 bytes to the file,
also when its name ends in `.m3u`.

Some names mean two things. These rules keep them apart:

- **M3U:** players try UTF-8 first. When the whole file also makes sense as UTF-8, the names with
  other letters are left out (`encoding`).
- **PLS:** programs drop the spaces at the end of a line, so a name that ends in one is left out.
- **XSPF:** a web address keeps its escapes. A file, also behind `smb://` or `nfs://`, gets them.
- **Kodi's `smb://` lines** hold the plain name. Kodi escapes it when it opens the file, so an
  escape written there would name another file.
- **Windows folders** are compared as Windows does: `ß` and `ss` are two folders.

## Confirming a Review playlist

Execute reads the Review selection in one SQLite snapshot outside the shared Plex lock. It takes
the lock for the exact plan and rereads the chosen inventory and candidate facts in batches
by ID. It also compares the entire saved settings document and available roots. A change to those
inputs requires a new preview. A lease heartbeat or a newly matching track outside the chosen list
leaves this plan valid. The preview still binds the exact target and order, and can be consumed once.

Recently fixed membership and ordering stay on the selection snapshot and are bound by the
confirmation digest. The recheck includes each chosen file's indexed size and modification time.

## Large Plex playlist changes

Large fixed selections can store consecutive inventory IDs as ordered pairs of first ID
and length in the existing recipe document. Reads bound expansion to a million IDs,
reject duplicates and validate the normal recipe. Sparse selections still have to fit
the 32,768-character document. A rule stores its conditions independently of match count.

The desktop compares the orders on a worker and displays 250 songs per page.
For more than 500 uncached paths, `iter_track_plays(verify_paths=True)` checks the full Plex
listing. A confirmation covers both the single matches and each omitted path and reason.
`review_existing` records an explicit destination choice. Older requests without that choice
still consult `plex_playlist_refresh_existing` for playlists outside BeatNeat.

When either order has over 500 entries, the writer saves the old keys in the same transaction
as STARTED and checks the stored digests of the keys and entry IDs before changing Plex.
For small edits, `single_steps` finds the longest subsequence that can stay in place. The
writer removes specific entries, appends new tracks and moves only displaced entries.
For a larger rewrite the recipe keeps the common prefix, removes reviewed IDs from the
tail and appends at most 250 songs per request. EDIT_STEP or
UNDO_STEP records the exact permitted prefixes before each part. Checked pages bind the new
entry IDs. A full read verifies the final list. Undo after a stop requires a matching prefix
and the original backup. It refuses unrelated edits.

Repeat removal saves the original entry IDs, song keys and approved removals in the
same transaction as confirmation consumption. Above 500 entries, the writer reads back
the parts before sending a removal. Step receipts store counts and order digests. Undo
reconstructs each pending step from the original order and confirmed Add receipts.
A missing receipt never gives authority over a fresh entry. Short, older receipts
continue to use their inline orders. File recipes use the same selection size as Plex
and the playlist file journal still checks the 8 MB byte limit.

## Saved playlist recipe deletion

The local deletion preview grants one hour to confirm the saved recipe's exact snapshot.
The repository deletes the recipe and its pending preview in one transaction. Plex and its
append-only playlist change journal are outside this transaction. Undo of a previous Plex change
still works from its journal receipt after the recipe is removed.

<details>
<summary><strong>Plex source identity</strong></summary>

- Source identity needs complete normalized paths, or the single supported QNAP volume-prefix
  omission (`/share/CACHEDEV1_DATA/...` read as `/share/...`); there is no arbitrary suffix
  matching.
- Two explicit different volumes are never aliases.
- Persistent hints freshly validate both the expected mapped path and the actual Plex Part path;
  invalid hints are evicted.
- Comparison rejects unrelated Parts even when every metadata field agrees.
- Punctuation normalization is kept; identity is not a filesystem inode claim.
- Tests cover wrong-copy cache insertion and restart, comparison, multipart paths, QNAP ambiguity,
  old weak dossier refresh and manual/strong-cache preservation.

</details>

<details>
<summary><strong>The Artist-only lane</strong></summary>

The local Artist-only Plex lane is separate from automatic album/version holds.

- Eligibility comes from the batch's current-run candidate checks and the entire append-only Review
  decision history; any human decision stays protected even after a later automatic approval.
- The value is the current audited local Artist, not the candidate value.
- Required Review needs agreeing candidates and any explicit filename Artist.
- Clearance and source health are rechecked at the worker boundary, and the Artist-only field scope
  is forced before the transaction. The lane changes no media, Album, artwork or Review decision.

</details>

<details>
<summary><strong>Plex verification of applied items</strong></summary>

A successful tag/path/artwork write is not proof that Plex converged, so final scoped/full Plex
reporting covers committed applied items.

- `_record_full_auto_plex_verification` binds renamed items to target-path verification and keeps
  applied receipts/counts while adding Plex Attention when full convergence is different or
  unverified.
- The shared result, batch aggregation, workflow completion count and desktop expose the exact
  residual scope. Independent numbering Attention is kept.
- Final result artifacts must be retained, because per-track events precede final Plex
  verification.

</details>

<details>
<summary><strong>Narrowed lane reports</strong></summary>

- The full Plex comparison status and differences are preserved before a lane's report is
  narrowed. An Artist-only success with remaining or unknown full differences becomes the
  attention-marked outcome `no_changes_plex_partially_synchronized`, not a whole-track success.
- The desktop reconciles final no-change outcomes after Plex completes.
- Explicit album-container merge counts propagate through lane/chunk/retry aggregation with unique
  operation identity; incomplete or conflicting evidence yields null, never an invented zero.

</details>

<details>
<summary><strong>Identity-only Plex scopes</strong></summary>

The uncertain-release bound of a saved automatic approval follows identity-only metadata/filename
commits into exact per-path Plex scopes: Title/Artist only, without Album, Album Artist, Date or
artwork publication. Canonical/manual members of the same lane keep their own authority.

</details>

<details>
<summary><strong>Duplicate Plex albums</strong></summary>

`domain/plex_album_duplicates.py` holds the pure rules: `album_title_identity` (title key, edition
words, disc suffix, placeholder), `artist_identity_key`, `agent_album_guid`, `decide_group`
(causes, agent identity, keep-separate reasons, the primary through `choose_primary`, proof) and
`tag_disagreements` (values, targets and the file plan).

`application/plex_album_duplicates.py` (`PlexAlbumDuplicateAuditor`) pages the catalog, groups it
(`group_catalog`), reads a page of groups' containers in parallel, maps paths, takes inventory
tags or reads files under a `TagReadBudget`, samples MusicBrainz ids (`audio/release_identity.py`)
and decides each group; `ArtistAliases` asks the local MusicBrainz alias graph; `artist_groups`
lists an artist's albums with `list_albums_of_artist`. Plex client: `list_albums_page`,
`list_albums`, `read_albums` (`PlexAlbum`).

`automation/plex_album_duplicate_operations.py` (`PlexAlbumDuplicateOperations`, over the narrow
`AlbumDuplicateHost` protocol so a read-only host can run it) implements the audit (catalog cache,
pages, JSONL report), the consolidation preview and execute (digest, journal, merge through
`_run_plex_mutation`, verification in `_verify` through `list_albums_of_artist`), `artist_groups`
and the journal listing. The journal is `db/plex_album_merge_repository.py`
(`PlexAlbumMergeEventStore`, migration `0061_plex_album_merge_events`; `PlexAlbumMergeOperation`
has `origin` and `folder`). `AutomationService` keeps thin delegates
(`audit_plex_album_duplicates`, `preview_plex_album_consolidation`,
`execute_plex_album_consolidation`, `plex_album_merge_journal`).

Desktop: `AlbumDuplicatesTool` (`ui/album_duplicates_tool.py`) on the redesigned page; Tools > Plex >
Duplicate albums and Library > More > Duplicate albums in Plex.

- The check reads every page of groups (`ALBUM_PAGE`). It never passes `is_cancelled` to the
  analysis: a group whose reads were cut short would look like one to keep separate. A stop takes
  effect between two pages, or while the catalog is read, and `next_offset` is the first group not
  yet listed.
- The groups are worked out once for each check. `_listing` keeps them, their first decisions and the
  counts beside the album catalog they came from, so a later page only reads its own albums. A new
  catalog, other artists or a merge work them out again. With 32,000 albums and 2,000 groups the 20
  pages take 0.7 s instead of 23.6 s, without the time Plex needs.
- The option `splits` reads the Various Artists splits last. A stop there goes on behind the last
  group. There is one row for each folder, because the repair selects whole folders.
- `apply_label` names the change for the chip in view. `preview` and `apply` go by the rows and the
  plan, never by the chip.
- No row starts ticked: neither change has an Undo.
- Continue compares the kept rows with the current list (`_goes_on`, without details) and starts
  over when it differs. Its result is the whole list (`continue_replaces`).
- `_Read` holds what the check left open: unknown names, albums without an artist, and tracks the
  look for splits could not compare. A group that Plex did not return in full is an `unread` row.
  A folder stopped by the setting, one with undecided tags and an album with too many copies are
  `unsolved`. `_none` words "nothing found" by what was looked for.

What is merged is what was shown:

- `preview` plans the ticked albums, then compares every plan entry with its row: the copy that
  stays, the ones that join it, their track counts and their folders (`plex_details.plan_as_shown`,
  also used by Plex artist items). What differs is left out and the rest is planned again.
- `execute` reads each group once more just before its merge (`_still_as_confirmed`, through
  `PlexAlbumDuplicateAuditor.group_now`). The reads go out together: with 40 merges and 20 ms for
  each request, the whole batch took 4.1 s instead of 3.2 s.
- Ticked folders are compared by their number of tracks. That plan may come from the ten-minute
  list, so a difference reads Plex once more before a folder is left out.
- `same_folder_parts` of an audit group says which copies merge inside a folder and which stay.
- The log names every merge before Plex gets the first one.

After a change:

- `LookAgain` (`ui/plex_details.py`) puts the reason in a cell of every row that comes back: Plex
  changed it, or did not confirm it. The page drops the tick of a row whose cells differ. From the
  second time the reason has a number, so the cells always differ.
- An album that was merged by folder comes back with `needs_choice`, because its question said that
  the other copies stay.
- `forget_plex_lists` drops the lists this window keeps, because a server drops only its own.
- `recheck` reads the artists' album lists (`artist_groups(group_ids=)`) and checks the files of
  filed folders (`plex_check`). It never reads the whole library: with 32,000 albums a merged album
  took one request and 18 ms, a check 1.7 s without the time Plex needs.
- A row is a folder and the result counts files, so `written` is empty for filed folders: only the
  check of their files says that they are done. A folder is done when Plex shows every file of it
  under Various Artists; a file Plex doesn't list is not done.

Tests: `tests/unit/domain/test_v0744_plex_album_duplicate_rules.py`,
`tests/unit/automation/test_v0744_plex_album_duplicates.py` (fake Plex),
`tests/unit/automation/test_v0744_plex_album_duplicates_interfaces.py`,
`tests/unit/automation/test_v099e_album_audit_once.py`,
`tests/unit/automation/test_v099e_plex_merge_again.py` (changes while a batch runs),
`tests/unit/db/test_v0744_plex_album_merge_events.py`,
`tests/ui/test_v099e_duplicate_albums.py` (the page),
`tests/ui/test_v0744_plex_album_duplicates_dialog.py` (the group's full account).

</details>

<details>
<summary><strong>Repeated tracks in a playlist, on the desktop</strong></summary>

Since 0.9.11 [the Playlists page](#the-page) does this. The operations
`plex.playlists.repeats.*` (`automation/plex_playlist_repeats.py`) stay for the terminal, HTTP and
MCP, and Activity undoes earlier removals with them.

</details>

<details>
<summary><strong>The automatic follow-up's notes and kept artists</strong></summary>

In **Prepare and show me**, `db/plex_preparation.py` watches the inventory generation alongside
the media journals and the saved comparison timestamp. A rescan can change a waiting song
without adding a write to a journal. Keep the path through an incomplete read and compare
the current file again when available. `automation/plex_preparation.py` only previews. A
matching song leaves the list unless its own album or artist still needs review.

`AutomationService._plex_attention_items` gives each attention item a plain `message` and
`steps` (`application/plex_attention`: `artist_mismatch`, `artist_reason`,
`not_found_message`, `several_items_message`, `other_path_message`, `still_different_message`,
`poster_not_applied_message`; a `not_in_plex` comparison item's `plex_match` comes from
`PlexClient.list_tracks_for_paths(ambiguous=)`); the reason codes stay in
`plex_artist_mismatch`. `application/plex_followup.followup_notes(result, paths, kept, earlier)`
turns a sync's result into one `AttentionNote` per file that still needs you (stored as
`PlexAttentionNote`). An artist difference whose `PlexKeptArtist` names the same two artists
(`is_kept`) needs nothing, unless Plex also differs in other tags (`kept_remainder`: a
`different` note for them). An artist difference back in the same words as its `earlier` note
loses `synchronize` (`after_same_retry`). A request that failed for the whole scope names every
file. `followup_failures` is its `{path: message}` view; a stored overnight reason is cut at a
sentence (`sentence_cut`), and the overnight Activity row uses the whole message.

The notes and kept artists live in `plex-attention-<profile>` (`PlexAttentionRepository`, a key
beside `plex-followup-<profile>`, so a 0.9.6 reader of the follow-up is unaffected).
`update_with_followup` changes both documents in one transaction under the follow-up's lock.
Writers: `automation/plex_followup_nightly.save_server_followup_result` and the server's
overnight `_check_scope` (`replace_notes`), `automation/plex_followup_operations`
(`plex.followup.get`, `plex.followup.keep_artist`, `plex.followup.reopen`), and the desktop's
`PlexSyncController` (`_save_followup` with the checkpoint, writing the notes in the same
transaction only when they or the failed files changed, at most `MAX_STORED_NOTES` (2,000), those
only a person can settle first; `keep_plex_artist` and `reopen_plex_artist` through
`keep_artists` and `reopen_artists`). A stored document that is not valid as a whole is read entry by entry
(`_read_document`: unknown fields ignored, only invalid notes or kept artists skipped), so the
kept artists survive; damaged JSON is replaced by the next write; a later version's document is
read but never overwritten (its notes write is skipped and logged, and a Keep or Undo through
`update_with_followup` is refused as a whole).

Keep and its Undo need the writing role (`_attention_writer_profile`). In a read-only window
the click asks to switch (`WriterLeaseController.ask_to_write`) and retries the same Keep or
Undo. When this window writes but the follow-up was read while it was read-only
(`_checkpoint_owns_writer` false) or a read is under way, the controller reads it again as
the writer and runs the Keep or Undo after that read (`_after_checkpoint_read`), so a
switch to writing never acts on the read-only copy. A Keep or Undo clicked while any re-read
runs (the overnight timer's too) waits for it the same way; one with nothing left to act on
says so (`SYNC_DIALOG_KEEP_GONE`, `SYNC_DIALOG_REOPEN_GONE`).

The desktop banner (`_show_attention_banner`) shows the first failed file a person must settle
with its note's own words and the note's steps as at most two actions; `synchronize_failed_automatic`
and `check_failed_automatic_catalog` compare only `_retryable` files and keep their notes for
the result; `_settle_failed_automatic` drops the files a later automatic sync no longer reports
(library identities memoized in `_key`). An automatic sync's "needs attention" notice tells only
failed requests; its files that still need you have the banner. `_record_attention_activity` writes
one FAILED Activity row per file (at most `ATTENTION_ACTIVITY_ROWS`, then one row for the rest).

Tests: `tests/unit/automation/test_v097p_plex_attention.py`,
`tests/ui/test_v097p_plex_attention_banner.py`.

</details>

<details>
<summary><strong>Playlist entries follow moved files</strong></summary>

`domain/plex_playlist_carry.py` holds the pure rules: `capture_memberships` (each entry of a
moving item with its position and up to `NEIGHBOUR_COUNT` (8) neighbour entry ids on each side)
and `plan_carry` (`already_present`, `relinked_by_plex`, `replace_in_place`, or `insert` after the
nearest surviving neighbour, at the top, or appended). `PlexClient` provides `list_playlists`,
`list_playlist_items` (paged, fail-closed), `add_playlist_item`, `move_playlist_item`,
`remove_playlist_item` (`PlexPlaylist`, `PlexPlaylistItem`) and `plex_path_match_key`.

`automation/plex_playlist_operations.py` (`PlexPlaylistOperations`):

- `scope(sources, operation_kind=..., successors=..., lazy=..., moving=...)` is the context
  manager every file-moving operation runs its move in. It reads the static playlists once per
  operation (lazily for Full Auto, at the first move) and journals `CAPTURED`.
- `scope.moved(source, successor)` journals `RETARGETED` (also for open carries whose successor is
  the moving file).
- On exit, files that did not move are `ABANDONED`; moved ones are carried at once when Plex
  already knows the successor.
- A nested scope (Full Auto -> Review Apply, auto-deduplicate -> recycle) delegates to the
  enclosing one through a thread-local stack.
- `apply` (one process-wide lock) resolves each successor by exact path, never takes the moved
  file's own old item, skips carries whose source still exists, reads each playlist, plans,
  adds/moves/removes through `_run_plex_mutation`, re-reads to verify and journals `CARRIED` or
  `FAILED`. A playlist read that raises `PlexNotFoundError` (HTTP 404) ends that carry as
  `ABANDONED`. Other read errors remain retryable.
- `apply_after_sync` runs it from `execute_plex_sync` with the verified rating keys.
- `memberships(paths)` reports the playlists of files (used by the duplicate-copies plan).

Hooks: `execute_library_delete` (`successor_paths`), `execute_duplicate_recycle`
(`playlist_successor`, default `_duplicate_keeper`), `execute_auto_deduplicate`,
`execute_filename_rename` and its undo, `_apply_full_auto_filename_only`, `execute_review_apply`,
`_execute_full_auto_single_rewrite`, `undo_review_apply`, `execute_bulk_review_apply` and its undo,
`execute_lossless_conversion` and `execute_full_auto` (a lazy outer scope around
`_execute_full_auto_in_scope`). The desktop workers that call application services directly
(single and bulk Apply and Undo, duplicate removal, Auto Deduplicate, rename and its Undo) use
`MainWindow._playlist_carry_scope`, which opens the same scope through
`_automation_service_for_window()`.

The journal is `db/plex_playlist_carry_repository.py` (migration
`0062_plex_playlist_carry_events`).

Tests: `tests/unit/domain/test_v0745_plex_playlist_carry_rules.py`,
`tests/unit/automation/test_v0745_plex_playlist_carry.py` (a fake Plex that purges and relinks),
`tests/unit/automation/test_v0745_plex_playlist_carry_interfaces.py`,
`tests/unit/db/test_v0745_plex_playlist_carry_events.py`.

`automation/rename_user_data.py` (`RenameUserDataOperations`, setting
`plex_rename_user_data_carry`) rides on the same scope:

- `CarryScope.__init__` asks `_rename_user_data_capture` for a `RenameCapture` (none for
  `REMOVAL_KINDS`: `library.delete`, `duplicates.recycle`, `duplicates.auto_deduplicate`).
- `ensure_captured(sources)` captures the user data of `sources` (a nested scope passes only its
  own files; the service's path identity cache through `_cached_plex_identity_tracks` first, then
  `_rating_keys` with the scope's files in the same folders, cached per scope;
  `PlexClient.read_user_data`) and journals `STARTED` in `rename_user_data_events`
  (`RENAME_USER_DATA_SPEC`, migration `0088_rename_user_data_carries`) for items
  `worth_carrying`.
- `moved` journals `MOVED` and supersedes an open entry whose successor was this file
  (`NOT_NEEDED`, `superseded_by`); `finish_user_data` journals `ABANDONED`.
- `execute_plex_sync` calls `apply_after_sync` beside the playlist carry: `plan_plex_carry`
  (`prefer_kept`, `add`, `user_added`), `DuplicateUserDataOperations._apply_plex_writes`, one
  batched read-back, then `CARRIED`, `PARTIAL`, `FAILED` (retried) or `NOT_NEEDED`; `undo` reuses
  `_undo_plex`.
- One process-wide `RLock` serializes the carries and the captures' look at open entries.
- Operations: `plex.renames.user_data.list`, `.carry.preview`, `.carry.execute`, `.undo`.
- Tests: `tests/unit/automation/test_v08xrc_rename_user_data.py`,
  `tests/unit/db/test_v08xrc_rename_user_data_migration.py`.

</details>

<details>
<summary><strong>Album splits after a Plex sync</strong></summary>

`automation/plex_album_split_repair.py`:

- `PlexAlbumSplitRepair` is built per operation by
  `AutomationService._plex_album_split_repair(client, mapper, settings, origin=..., batch_id=...)`
  with the duplicate-albums `PlexAlbumMergeEventStore`, `PlexAlbumDuplicateAuditor` and
  `_run_plex_mutation`.
- `SplitTrack.from_comparison(item)`; `album_watermark(client, library_key)` wraps
  `PlexClient.latest_album_rating_key` (`sort=id:desc`); `cross_artist_splits`;
  `summarize(exact_outcomes, split_report)` gives the `album_consolidation_*` result fields.
- `merge(...)` journals `STARTED` (origin, cause, batch, folder, every container as
  `_Container.journal`), sends `merge_metadata_items`, journals `MERGED` / `FAILED` and verifies
  (`read_albums` of the primary and the duplicates, `list_album_tracks` of the primary) into
  `VERIFIED` / `UNVERIFIED`.
- `exact_cohort(...)` is the exact-cohort membership check plus `decide_group`.
- `same_folder_splits(tracks, reparented=..., pre_edit_parents=..., watermark=...,
  require_watermark=..., merge=...)` groups by Plex artist, folder (`folder_key`), album artist and
  title identity, reads the artist's same-title containers (`list_albums_of_artist`,
  `list_album_tracks`, cached per run), proves ownership (`_not_artifact_reason`) and decides with
  the auditor; `_primary` prefers a container that is not the operation's own.
- `_same_folder_group`: `supported()` also needs the library key; an artist listing that fails is
  a `remaining` entry `albums_unreadable`, never treated as "no split".

In `execute_plex_sync`:

- `album_start_watermark` is read after `_configured_plex()`.
- `pre_edit_parents` collects the `artwork_rating_key` of the preview comparisons and of each
  resolved comparison before its edits.
- `_apply_plex_comparison_update` marks an item `album_reparent_sent` when its edit carried
  `album`; `note_reparented` collects those rating keys after the matched pool, each resolution
  pass and each residual retry.
- The matched pool runs `_plex_reparent_phases(matched, fields_for_item)` (one reparenting edit per
  album artist first).
- `_consolidate_plex_album_parents(..., repair=...)` returns five values (the fifth: journaled
  outcomes) and runs `repair.exact_cohort`; `_plex_album_consolidation_groups` ignores a `date`
  difference whose Plex side is empty.
- `_repair_plex_album_splits` runs after it for every sync; unverified or failed merges go to
  `failed_items`. `_combine_plex_lane_results` adds `_combine_album_consolidation`.

Tests: `tests/unit/automation/test_v0749_plex_album_splits.py` (a fake Plex that makes one
container per reparenting edit) and the exact-cohort test in
`tests/unit/automation/test_service.py`.

</details>

<details>
<summary><strong>Plex read retry</strong></summary>

`application/plex_integration.py`: `PlexUnavailableError(cause, attempts)`, `_unavailable_error` /
`_http_error` in both transports; `PlexReadRetryPolicy`, `PlexReadRetry.run` (only `_container`
reads go through it; `_command` and uploads never do); `PlexClient(read_retry=)`, `.read_retry`,
`.with_read_retry`. The service gives every `_plex_client` a fresh retry
(`automation.service.plex_read_retry(settings)`; tests that patch `_plex_client` bypass it).
Settings `plex_read_retry_attempts`, `plex_read_retry_seconds`
(`ui/plex_read_retry_settings.PlexReadRetrySettingsGroup`).

Tests: `tests/unit/test_v0758_plex_reads.py`, `tests/ui/test_v0758_plex_read_retry_settings.py`.

</details>

<details>
<summary><strong>Folder-scoped lookups and artist album listings</strong></summary>

- `list_tracks_for_paths(group_by_folder=True)` with `_folder_candidates`
  (`list_tracks(folder=, max_pages=)`, `_FOLDER_QUERY_MIN_PATHS` 2, `_FOLDER_QUERY_MAX_PAGES` 1).
- `list_albums_of_artist(library_key, artist)` (`type=9&artist.id=`; fails closed on a foreign
  album) is the only artist album listing. An artist's `/children` (its "Albums" hub) leaves out
  albums with a Subformat, such as compilations, so nothing reads it. Users:
  `PlexAlbumDuplicateAuditor.artist_groups`, `PlexAlbumDuplicateOperations._verify`,
  `PlexAlbumSplitRepair._same_folder_group` and `artist_name_operations.plan_artist_merge`
  (`library_key` argument).
- `artist_name_merges.read_merge_now` reads one confirmed merge's artists, their tracks and the
  joining artists' albums in parallel, right before that merge. `kept_difference` and
  `joining_difference` compare them with the confirmation.
- `plan_artist_merge` refuses a duplicate whose tracks point at an album the catalog does not list
  (`albums_not_in_catalog`); the merge result has no unlisted-album shells.
- Test fakes: `FakeArtistPlex.album(subformat=)`, `.catalog_lag`, `.unfiltered`,
  `.artist_children_requests()` (artist-name tests); `SplittingPlex.album(subformat=)`,
  `.new_album_subformat`, `.artist_children_reads` (album-split tests).

</details>

<details>
<summary><strong>Post-write Plex steps</strong></summary>

`automation/plex_post_write.py` (`failure_document`, `unavailable_cause`, `read_retry_document`)
reports Plex failures after a write without failing the write. Users:
`ReleaseIdOperations._plex_album_groups` (through `PlexAlbumDuplicateOperations.artist_groups`,
falling back to `audit` when a listing is incomplete), `ArtistNameOperations._synchronize_plex` /
`_check_album_splits` / `_exact_plex_credits`, and the duplicate-copies `_synchronize_plex`.
`plex.sync.preview` / `.execute` arguments go through `_plex_sync_scan_scope` and
`_plex_sync_fields` (service) and `PlexSyncScopeRequest` (HTTP); the MCP tools route through
`service.invoke`. Tests: `tests/unit/automation/test_v0758_plex_post_write.py`.

</details>

<details>
<summary><strong>New-item lookups and the scan wait</strong></summary>

- `PlexClient.latest_track_rating_key` (`type=10&sort=id:desc`, one row) and
  `PlexClient.list_tracks_added_after(after_rating_key, max_tracks)` -> `PlexNewTracks(tracks,
  complete, pages)` (`_NEW_TRACK_PAGE_SIZE` 500, `_NEW_TRACK_MAX_TRACKS` 4,000; stops at the
  watermark, a short page, the bound, or keys that do not descend); `resolve_new_item_tracks`
  (exact NFC spelling, one holder, `match_strategy` `new_item`).
- `automation/service.py`: `_PlexLookupContext` / `_PlexLookupTelemetry` live in the
  `_PLEX_LOOKUP_CONTEXT` `ContextVar`, set by `execute_plex_sync` (a wrapper around
  `_execute_plex_sync` that adds `lookup_telemetry`, `stage_seconds` through `_plex_stage_seconds`
  and `elapsed_seconds`).
- `compare_plex(new_items_after=, pending_discovery=)` uses the context's watermark by default;
  worker threads do not inherit it and fall back to the plain lookups.
- `preview_plex_sync` / `execute_plex_sync(new_items_after=, pending_discovery=)` are internal
  arguments; `_plex_pending_discovery` keeps only files under a scan root; both are part of the
  confirmed scope and of `_plex_preview_request_key`.
- `_plex_new_item_check` is the scan wait's probe (with `chunk_tracks=len(targets)`).
- `_wait_for_plex_scan(progress_grace_seconds=, max_seconds=)` extends its deadline while the scan
  progresses (`_PlexConvergenceProbe.last_progress_at`, `_extended_scan_deadline`,
  `_PlexScanWaitStats.extended_count`). Settings `plex_scan_progress_wait_seconds`,
  `plex_scan_wait_max_seconds`.
- `_cached_plex_identity_tracks`; `_remember_plex_path_identities` persists only on change
  (`_PLEX_PATH_IDENTITY_REFRESH_SECONDS`, 24 hours).
- Tests: `tests/unit/test_v0759_plex_new_items.py`,
  `tests/unit/automation/test_v0759_unify_plex_lookups.py`.

</details>

<details>
<summary><strong>Plex steps of an artist-name unification</strong></summary>

- The unification's `plex.sync` carries playlist entries (`apply_after_sync`);
  `_synchronize_plex` keeps its `playlist_carry`.
- `ArtistNameOperations.execute(..., merge_album_splits=True)` (bound into the preview authority)
  reads `_album_watermark()` and `_track_watermark` before writing, passes the sync's
  `album_consolidation_*` fields and `failed_items` through `_synchronize_plex`, and after the
  artist merges runs `_check_album_splits` (a fresh `compare_plex` of the written targets,
  `same_folder_splits` with `require_watermark=True`). `_status` turns `attention` on a failed
  check, an unverified or failed merge, or an own split left.
- `_synchronize_plex(fields=, renamed=, new_items_after=)` (also from `undo`) syncs
  `_plex_sync_fields` (`_ARTIST_PLEX_FIELDS`, or `_ALL_PLEX_FIELDS` with
  `artist_unify_plex_sync_all_fields`); the preview's authority binds `plex_sync_fields` when it
  differs from the artist fields. `_check_album_splits(new_items_after=)`; `_exact_plex_credits`
  goes through `_cached_plex_identity_tracks`; `timing` / `_seconds_since` report durations.
- Settings group `ui/plex_batch_sync_settings.PlexBatchSyncSettingsGroup`.
- Tests: `tests/unit/automation/test_v0759_unify_plex_sync.py` (end to end with a scanning
  `FakeArtistPlex`), `tests/ui/test_v0759_plex_batch_sync_settings.py`.

</details>

<details>
<summary><strong>Plex artist repair</strong></summary>

- Rules (`domain/plex_artist_repair.py`, pure): `CLASSES`, `RELATIONS`, `IdentityRef`
  (`plex_guid`), `TrackFact`, `ItemFacts`, `title_relation` (strongest first; `credited_acts`,
  `uninverted`, loose keys for diacritics and joint credits), `classify`, `title_homes` /
  `is_duplicate` / `as_duplicate` (items titled for an identity), `plan_repair` (`RepairSettings`,
  `RepairPlan`, `RepairStep`, `RefileTrack`; `_mixed_plan`, `_retitle_plan`, `_refile_plan`),
  `sort_title`, `planned_sort_title`, `AuditCounts`, `BLOCKER_MESSAGES`.
- Audit (`application/plex_artist_audit.py`): `expected_album_artist` (the
  `service._plex_album_artist_value` rule plus compilation originals; a test pins the parity),
  `read_inventory_index` (all rows or exact normalized paths; VA-original marker),
  `InventoryIndex` (NFC/NFD path lookup), `IdentityResolver` (the artist-name model's
  `target_for`, identities, the alias graph; generic credits), `read_artist_catalog` (artists from
  the model's Plex read, tracks from `PlexClient.list_track_membership`), `track_facts`,
  `item_facts`, `audit_catalog`, `ItemAnalysis.document`, `repair_settings`.
- Plex client: `PlexArtistDetails`, `PlexTrackMembership`, `read_artist_details`
  (`includeFields` with `name,locked` so the `Field` locks keep their attributes),
  `list_track_membership`, `list_artist_membership` (paged `allLeaves`, complete or
  `PlexIntegrationError`), `edit_artist_title` (`type=8`), `match_item` (online agent guids only).
- Operations (`automation/plex_artist_repair_operations.py`): `PlexArtistRepairOperations` with
  `audit` (`_snapshot` caches keyed by database, server, library, settings and the model's
  `built_at`), `preview` / `_plan_item` (re-read each item, its membership and the inventory rows
  of its files, and replace the item's own title in the homes index), `execute` / `_repair` /
  `_unmatch` / `_retitle` / `_refile` / `_verify_once`, `undo` / `_undo_operation`, `journal` and
  `_locked_by_repair`; `invalidate_plex_artist_cache`.
- Journal: `db/plex_artist_repair_repository.PlexArtistRepairEventStore` (migration
  `0065_plex_artist_repair_events`).
- Service and interfaces: `audit_plex_artists`, `preview_plex_artist_repair`,
  `execute_plex_artist_repair`, `undo_plex_artist_repair`, `plex_artist_repair_journal`;
  capabilities and `invoke` handlers `plex.artists.*`; HTTP `/v1/plex/artists/...`
  (`PlexArtistAuditRequest`, `PlexArtistRepairRequest`, `PlexArtistRepairUndoRequest`,
  `PlexArtistJournalRequest`); MCP `plex_artists_*`.
- Settings `plex_artist_repair_lock_titles`, `plex_artist_repair_unmatch_contradicting`,
  `plex_artist_repair_refile_tracks`, `plex_artist_repair_joint_credits`
  (`ui/plex_artist_repair_settings.PlexArtistRepairSettingsGroup` on Settings > Plex and media servers).
- `scripts/measure_plex_artists.py` is a read-only measurement (`--catalog-cache` analyses a saved
  catalog; `merge` counts, `merges.jsonl`; `tests/unit/test_measure_plex_artists.py`).
- Tests: `tests/unit/domain/test_v0762_plex_artist_repair_rules.py`,
  `tests/unit/application/test_v0762_plex_artist_audit.py`,
  `tests/unit/automation/test_v0762_plex_artist_repair.py` (a synthetic Plex: listing, field
  locks, artist edits, unmatch and match, reparenting, a Plex that files a track back),
  `tests/unit/automation/test_v0762_plex_artist_repair_interfaces.py`,
  `tests/unit/db/test_v0762_plex_artist_repair_events.py`,
  `tests/ui/test_v099e_plex_artists.py` (the page), `tests/ui/test_v0762_plex_artists_dialog.py`
  (the item's full account and the settings).
- Desktop: `PlexArtistsTool` (`ui/plex_artists_tool.py`) on the redesigned page. One check reads
  every class but `ok`, then the `ok` items with a stale sort title, then the first 1,000 that
  agree. Only its first call refreshes; the rest come from the cached snapshot. A stopped read
  keeps nothing, so the tool is `cancellable` and not `resumable`.
  - An artist with several items is one row (`merge:<identity>`). Its plan names the item that
    stays, which selects the whole group.
  - A merge has no Undo. The adapter keeps the last repair's batch, so **Undo repairs…** still
    works after a merge and after another check.
  - `_REASONS` puts each refusal code in plain words. A code without words says "It cannot be
    repaired here."
  - An item under **Not repaired here** is `unsolved`. It is `unread` when some of its tracks
    could not be compared, also when the others agree (`partly_known_count`; those come first
    among the `ok` items). A typed name that no item has counts as `unread` too.

</details>

<details>
<summary><strong>Plex sort titles</strong></summary>

`domain/plex_artist_repair.py`: `planned_sort_title(current, title, current_title=)`,
`stale_sort_title`, `plan_repair(title_sort_read=, stale_sort=)`.
`automation/plex_artist_repair_operations.py`: `_sort_title_shown` (used by the verification and
by Undo) and `sort_title_followups` (journal-derived items that an earlier retitle left sorting as
their previous title; `audit_catalog(stale_sorts=)` and the preview plan them).

</details>

<details>
<summary><strong>Plex artist items on the desktop</strong></summary>

`PlexArtistsTool` (`ui/plex_artists_tool.py`) shows repairs and merges on the redesigned page.

- Repairs start ticked, because they have an Undo. Merges don't.
- A merge plan is compared with its row (the item that stays, the ones that join, their track
  counts); an artist that differs is left out. The preview also refuses an artist for which Plex
  added an item since the audit (`new_item`, from `list_artists_added_since`), and `execute` reads
  each artist once more just before its merge.
- A row that comes back is marked by `LookAgain`, as in Duplicate albums. A merge whose title Plex
  refused gives way to the repair of the item that is left.
- `recheck` calls `PlexArtistRepairOperations.items_now(rating_keys)`: those items, the other items
  of the same artists and their tracks (`allLeaves` of each), as documents of the audit.
- A merge leaves the Undo of the repairs before it. After that Undo `recheck` also reads the
  repaired items, because the page asks only for the rows of the last change.
- An Undo outcome with `can_retry` keeps the Undo: Plex did not answer or refused. An item that
  changed (`refused`) or is gone is not offered again.
- Tests: `tests/ui/test_v099e_plex_artists.py`, `tests/unit/automation/test_v099e_plex_reads.py`,
  `tests/unit/automation/test_v099e_plex_merge_again.py`.

**Long calls on another server.** `ui/tool_server_service.py` sends the merges, repairs and filed
folders as operation runs, and gives their plans and the Undo of repairs fifteen minutes
(`_LONG_CALLS`). Test: `tests/ui/test_v099e_server_routes.py`.

</details>

<details>
<summary><strong>Plex artist merges</strong></summary>

- Rules (`domain/plex_artist_merge.py`, pure): `MergeSettings` (`agent_match_canonical`),
  `MergeMember`, `MergePlan` (`canonical_source`), `plan_merge` (blockers, `_primary_order`,
  `_duplicate_refusal`, the retitle), `agent_matched_canonical`, `MergeCounts`
  (`canonical_sources`), `MERGE_UNDO_NOTE`.
- Audit (`application/plex_artist_audit`): `merge_settings` (reads
  `plex_artist_merge_agent_match_canonical`), `title_identity`, `merge_members`, `_merge_plans`;
  `ItemAnalysis.merge`, `AuditResult.merges`, `.merge_counts`, `.summary()`.
- Operations (`automation/plex_artist_merge_operations.py`): `PlexArtistMergeOperations` (a
  `PlexArtistRepairOperations` that shares the snapshot, the store, `_retitle` and
  `_locked_by_repair`): `preview_merge` / `_plan_group`, `execute_merge` / `_merge` /
  `_verify_merge` / `_verify_title`. It reports `canonical_source` in groups, refusals, authority,
  results and the journal.
- Journal: `PlexArtistRepairOperation.kind`; a `merge` is never `undo_available`, and `undo`
  returns `not_undoable` for a merge.
- Service and interfaces: `preview_plex_artist_merge`, `execute_plex_artist_merge`; capabilities
  and `invoke` handlers `plex.artists.merge.preview` / `.execute`; HTTP
  `/v1/plex/artists/merge/preview|execute` (`PlexArtistMergeRequest`); MCP
  `plex_artists_merge_preview` / `plex_artists_merge_execute`.
- Settings `plex_artist_merge_require_canonical_tags` (row `plexArtistMergeCanonicalTagsCheckBox`)
  and `plex_artist_merge_agent_match_canonical` (`PlexArtistRepairSettingsGroup.merge_agent_title`).
- Tests: `tests/unit/domain/test_v0763_plex_artist_merge_rules.py`,
  `tests/unit/automation/test_v0763_plex_artist_merge.py` (`MergingPlex`: Plex's merge and its
  sort-title behaviour), `tests/unit/automation/test_v0763_plex_artist_merge_interfaces.py`,
  `tests/ui/test_v099e_plex_artists.py`, `tests/ui/test_v0763_plex_artist_merge_dialog.py`,
  `tests/unit/domain/test_v0765_plex_artist_merge_agent_canonical.py`,
  `tests/unit/automation/test_v0765_plex_artist_merge_agent_canonical.py` (the synthetic Plex with
  an undecided identity), `tests/ui/test_v0765_plex_merge_spelling.py`.

</details>

<details>
<summary><strong>Merge spelling for several agent matches</strong></summary>

- `domain/plex_artist_merge.py` (pure): `multi_match_canonical` returns a `SpellingChoice` (the
  spelling, its `canonical_source` `musicbrainz_name` / `most_tracks`, the chosen and the matched
  items, or the review reason) for a group with two or more agent matches and no authority
  spelling. `MergeSettings.multi_match_spelling` (`MULTI_MATCH_SPELLINGS`),
  `MergePlan.spelling_review` (`SPELLING_REVIEW_MESSAGES`), `MergeCounts.spelling_reviews`.
- `plan_merge` puts the chosen item after "agent first" in `_primary_order` and passes the matched
  items to `_duplicate_refusal(decided_matches=)`, which then does not raise
  `distinct_agent_match`. `domain/artist_names.folded_spelling` is the comparison.
- Setting `plex_artist_merge_multi_match_spelling`: `musicbrainz` (default), `most_tracks` (the
  title of the agent-matched item holding most of the artist's tracks; a tie goes to review) or
  `review` (never picks). `application/plex_artist_audit.merge_settings` reads it;
  `merge_spelling_choices` re-plans every merge per choice (the measurement).
  `plex_artist_merge_operations` refusals carry `spelling_review` and `notes`.
- Desktop: `PlexArtistRepairSettingsGroup.merge_multi_spelling` (`MULTI_MATCH_SPELLINGS` labels,
  `MULTI_MATCH_SPELLING_ROW`, `set_search_terms`), `plex_details._merge_lines`.
- Tests: `tests/unit/domain/test_v0768_plex_artist_merge_multi_match.py`,
  `tests/unit/automation/test_v0768_plex_artist_merge_multi_match.py`,
  `tests/unit/test_v0768_measure_plex_spelling.py`, `tests/ui/test_v0768_settings.py`,
  `tests/ui/test_v0768_plex_merge_spelling.py`.

</details>

<details>
<summary><strong>Scan activities and folder-scan plans</strong></summary>

- `PlexClient.list_activities` / `library_scan_activities` (`PlexActivity`,
  `PLEX_SCAN_ACTIVITY_PREFIXES`). `_PlexActivityPeriod` (per scan request, in `_PlexScanWatch`)
  and `_PlexActivityMemory` (per service, `AutomationService._plex_activity_memory`, handed to
  every watch). `_wait_for_plex_scan(follow_activities=)` adds the outcome `activity_done`
  (`_PlexScanWaitStats.activity_done_count`): a scan ends when its Plex activity ends
  (`plex_scan_end_on_activity`, default on).
- Folder scans: `_plex_scan_plan` (execute) with the pure `_merge_sibling_scan_roots` and
  `_count_subfolders` scans a parent folder instead of many siblings
  (`plex_scan_parent_min_siblings`, default 3; `plex_scan_parent_max_subfolders`, default 40);
  the preview binds
  `scan_parent_policy`.
- A fake Plex transport that raises on unknown paths must answer `/activities` (see
  `tests/unit/automation/test_v0759_unify_plex_sync.py`).

</details>

<details>
<summary><strong>Scan waits after writes</strong></summary>

- `AutomationService._plex_track_watermark()` returns Plex's `latest_track_rating_key` (None on any
  failure). Full Auto stores it on its `_PlexScanWatch` (`new_items_after`) before the batch
  writes, and `_automatic_plex_after_apply` passes it to `preview_plex_sync` /
  `execute_plex_sync`; `DuplicateCopyOperations.execute` reads it before the carry and passes it to
  `_synchronize_plex`. With `new_items_after`, the execute's `wait_for_discovery_scan` probes the
  new items and applies `plex_scan_progress_wait_seconds` (default 120).

</details>

<details>
<summary><strong>Sync reconciliation and album-split merges</strong></summary>

- The Sync page groups local display reads with `plex_sync_comparison()` and requests a fresh
  catalog on the first part. These internal display reads issue no confirmation. For a complete
  scope, one fresh preview binds the selected paths or whole folders. Unticked fields travel
  by exact path in `leave_out`, including `album_merge`. A partial comparison or a remote
  writer can still use the checked per-part send path.
- `SyncNotes` binds each cover to the album key in the confirmed comparison. With
  `plex_refresh_metadata` on, the writer reads the track just before each upload, including the
  single bounded retry. A missing or changed parent leaves the cover for a new comparison.
  An edit that moves the song also leaves its cover for a new comparison.
- `preview_plex_sync` binds `merge_album_splits: false` when `plex_merge_sync_album_splits`
  (default on) is off, and `_execute_plex_sync` passes `merge=` to
  `_consolidate_plex_album_parents` and `_repair_plex_album_splits` (`same_folder_splits(merge=)`).
- 0.9.9: `MergeableSplits` (`plex_album_split_repair.py`) says which containers a sync may merge.
  `confirmed` holds the exact track and album keys for each split in the comparison.
  A confirmed update leaves any new split for the next comparison, except its own pieces.
- 0.9.10: `plex_moved_albums.py` puts the albums together that a confirmed sync took apart.
  `read_before` writes down every album key and the album of each song before the first request
  (`MovedAlbums`). `PlexAlbumSplitRepair.put_together` merges a piece only if its key is not in
  that list and it holds exactly the songs that this sync moved out of one album. It reads the
  members again in `on_dispatch`, right before the request (cause `own_pieces`).
  - `application/plex_album_joins.py` finds the album already in Plex that a song joins. The page
    writes it in the row and the service allows only that key. With several albums of the name
    there is no sentence and no join.
  - `SyncNotes` writes a "Compare again" line for each moved song at once, so Activity has it after
    a crash. `split_albums` reads the result for the page, also from several parts or runs.
  - `MovedAlbums.count` asks Plex once, after the last request, where the moved songs are now, and
    `report` says it. A stopped sync asks too, for 15 seconds at most. Nothing is reported from
    what BeatNeat did. `needs_one_date` marks what a new comparison would not list as a split
    album: "Compare again" alone doesn't help there.
  - `Sending.first` keeps the first Plex song and album keys across attempts, including songs
    first listed during the scan. Before dispatch, `SyncNotes.record_albums` saves the listings
    as private Activity receipts. A resumed operation reads only its own run and predecessors.
    This evidence is for counting only. Merge checks always use the newly confirmed preview.
  - `over_a_stop` groups the confirmed songs by their original album and intended release.
    It uses the final parents in `album_locations`. The page checks earlier parts again after
    the last part. A missing or conflicting parent puts that file in `album_unconfirmed` and
    prevents a report that the album is together.
  - `SyncReview.joined` brings all songs of a named album along, also those with a change of their
    own. That change isn't sent with this part, and `_without` keeps it out of the part's result.
  - `SyncReview._aside`: a song of the joined album can change between the two comparisons. Nothing
    is sent for it, and the other songs still join.
  - `SyncReview.unjoined`: files whose own rows did not name the album that a newer comparison
    finds. Plex listed the song later, or after a pause the album is the first run's piece. They
    are sent with `album_merge` left out, so they join nothing. `MovedAlbums.listed_since` does the
    same for a song that Plex lists while the sync runs.
  - `Sending.sent_with`: songs that get one album are sent by one part, the first that compared one
    of them. Only so can one request put together what Plex splits.
  - `execute_plex_sync(merges_confirmed=True)` fills it. Pass it only where somebody confirmed that
    comparison: `plex.sync.execute`, `plex.folder_sync.execute` and the page Sync to Plex. A job
    that previews and executes on its own leaves it out.
  - Without it, containers are merged only when a shared folder links them, or an album that was one
    before the edits (`together`). `held_splits` lists the others for the result, and
    `record_held_splits` for Activity (`tool_run`). A shared `_PlexScanWatch` names an album once for
    a whole batch.
  - `_plex_album_split_merge_plan(dates_sent=)` also lists the albums that are apart only while Plex
    has another date for some of their tracks.
  Desktop `ui/logic_settings.PlexSplitMergeSettingsGroup`.
- A sync preview shares one `SyncMembers` listing between large album and artist checks. It indexes
  paths by album and artist. The cover vote only looks up other current Library files. A failed
  membership read leaves artwork in `not_compared`. Artist name comparisons use the same folding
  as the client, with inventory and applied markers read in groups of 500. Verification after a
  write uses fresh membership.
- A cancellable sync checks before submission, in the worker and at the client request. The
  two fields needed to move a track must both be allowed. Activity records the field names and
  destination before the request and the outcome after it. Merges retain their own journal.
  `sync_rows` reports each field or merge as `unsent`, `unconfirmed` or `verified`.
  The three path lists summarize those requests. Continue keeps the receipts when a later
  comparison finds that the song matches.
- 0.9.9: `plex_sync_coverage.py` names what had no answer. `compare_plex` sets `not_compared` on an
  item, `_plex_artist_container_plan` and `_verify_plex_artist_containers` add the artists,
  `_plex_folder_gaps` the folders and their files that no comparison sees (`folders_left_out`,
  0.9.10: gone and out of reach apart, by the rule in `db/left_out_files.py`). No file is read for
  it.
- `_delayed_plex_rechecks(second_poster_recheck=)` adds a second delayed poster check after a
  sync (`plex_second_poster_recheck`, default on; desktop
  `ui/cover_followup_settings.PlexPosterRecheckSettingsGroup`).

</details>

<details>
<summary><strong>Unfetchable and smaller posters</strong></summary>

- `application/plex_poster_state.py`: `fetch_poster(client, artwork_path)` (a `PosterFetch`),
  `smaller_poster`, `upload_copy`, `majority_cover(votes, choice=)`. `_plex_poster_fetch` fetches
  one poster for the cover comparison (its dHash and size, or `missing` when Plex answers HTTP
  404/410 or no bytes). `PlexNotFoundError` and `PlexGoneError` identify those statuses even
  when the message changes. Both map to `http_404` for compatibility. On other failures the
  comparison says nothing. Only `PlexNotFoundError` splits a batch of artist or album keys for
  individual reads.
- `AutomationService._plex_artwork_equivalence` returns, as its third value, the files whose poster
  is not their cover for a reason the picture comparison cannot see: `missing`, `none` (Plex
  lists no poster while the file embeds a cover), `smaller`. `_plex_missing_posters` and
  `_plex_artwork_sizes` remain its helpers. `PlexClient.compare(..., poster_missing=)` (passed
  only when a finding exists) then reports `artwork_content_status` `poster_missing`.
- Settings: `plex_check_unfetchable_poster`: `poster_missing` (default; `plex.check` reports it and
  `plex.sync` and the resync upload the file's cover) or `presence_only` (such a poster counts as
  present). `plex_check_poster_size`: `smaller_is_different` (default; a poster less than half
  the size of the embedded cover's longer side, capped at `plex_poster_upload_max_pixels`, is
  `different_image` and the poster step uploads again) or `ignore`.
- The poster step: `_POSTER_STEP_STATUSES` (`different_image`, `folder_art_override`,
  `poster_missing`); `_posters_not_applied` (the files whose Plex album still does not show their
  cover, fetched again, with what was seen; a track filed in another album is left to the metadata
  re-check) drives one retry in `_plex_artwork_recheck_now`.
- Upload size: `_plex_safe_artwork_for_upload(..., max_pixels=, quality=)` sends a cover over
  Plex's 10 MB upload limit (`MAX_PLEX_ARTWORK_UPLOAD_BYTES`) as a JPEG copy at most
  `plex_poster_upload_max_pixels` (default 3000, 600-8192) on its longer side at
  `plex_poster_upload_jpeg_quality` (default 90, 50-100), smaller only when still too big; the
  file's own cover is never touched.
- Client: `PlexAlbum.thumb`, `PlexClient.list_item_posters` / `select_item_poster` (`PlexPoster`).
- Tests: `tests/unit/automation/test_v0801_poster_missing.py`.

</details>

<details>
<summary><strong>Poster audit and repair</strong></summary>

- `automation/plex_poster_operations.PlexPosterOperations` (no media file is ever written; the
  upload is a copy of the file's cover):
  - `audit` (`plex.posters.audit`, read-only) lists the library's albums (or the named ones) in
    rating-key order and fetches each poster with at most `plex_poster_audit_workers` (default 4,
    1-16) fetches at once: `ok`, `missing` (HTTP 404/410 or no bytes), `none` (no poster
    reference) or `unreadable`. A `missing`/`none` album is classified by its files' embedded
    covers: `repairable` (a majority cover under `plex_poster_repair_cover_choice`, next step
    `plex.posters.repair.preview`), `covers_disagree`, `no_embedded_cover`, `misidentified` (next
    step `library.deep_research` on its paths), `not_local`, `tracks_unreadable`. Paging with
    `limit`/`offset`/`next_offset`; `report` streams every album to
    `<data>/reports/plex-posters-*.jsonl`.
  - `misidentified_audit` (`plex.posters.misidentified.audit`, read-only): the same audit
    restricted to `misidentified` albums (and `no_embedded_cover` as a second list), with folders,
    each file's title, artist, album and album artist, the reasons and the research step.
  - `repair_preview` (`plex.posters.repair.preview`, read-only, 1-500 albums): each album's poster
    state (an `ok` one is `poster_ok` and left alone), the cover its tracks embed (source path,
    sha256, bytes, pixel size, votes) and the upload plan. The confirmation binds the albums, their
    actions and cover digests, the tracks' identities (path, size, mtime) and the two upload
    settings. Only the files' own covers are uploaded, never a provider image.
  - `repair_execute` (`plex.posters.repair.execute`): the preview again (the confirmation must
    match), then per album: journal `STARTED` in `plex_poster_repair_events`
    (`db/plex_repair_journal.PLEX_POSTER_REPAIR_SPEC`: the poster reference, the posters Plex lists
    and the one selected, the cover); the cover read again and its digest checked; the album's
    current rating key resolved (a write can re-key an album: `read_albums`, else the tracks'
    current album, else the album of a track's file); the upload; the poster fetched back (it must
    load, match the cover by perceptual hash and not be much smaller under
    `plex_check_poster_size`). One more upload after `retry_delay_seconds` (3.0), verify delays
    `verify_delays_seconds` (2.0, 5.0); then `REPAIRED`, `UNVERIFIED` (`poster_not_applied`, with
    what was seen) or `FAILED`.
  - `repair_undo` (`plex.posters.repair.undo`) selects again the poster Plex had selected before,
    where Plex still lists it (`UNDONE`); a poster Plex no longer lists cannot come back
    (`UNDO_FAILED` `former_poster_gone`, the upload stays). `repair_journal`
    (`plex.posters.repair.journal`) lists the journal.
- `plex_poster_repair_cover_choice`: `strict_majority` (default; more than half of the covered
  tracks embed the same image, otherwise `covers_disagree` for a reviewer) or `plurality`.
- `plex_poster_misidentified_check`: `folder_and_placeholders` (default; the folder's artist is
  not an artist the tags name, or the tags are placeholders such as "[Unknown Album]"),
  `placeholders_only`, or `off` (all listed as `no_embedded_cover`). The rule lives in
  `domain/placeholder_tags.py` (`PLACEHOLDER_VALUES`, `LIBRARY_CONTAINER_FOLDERS`,
  `MISIDENTIFIED_CHECKS`, `placeholder_value`, `placeholder_fields`, `album_folder`,
  `folder_artists`, `names_agree`, `titles_agree`, `misidentified_reasons`).
- Tests: `tests/unit/automation/test_v0801_plex_posters.py`,
  `tests/unit/domain/test_v0801_placeholder_tags.py`,
  `tests/unit/db/test_v0801_poster_riff_migration.py`.

</details>

<details>
<summary><strong>Regroup: shared containers</strong></summary>

- `PlexRegroupOperations` (`automation/plex_regroup_operations.py`) under
  `plex_regroup_shared_containers` = `move_tracks` (default): a container to merge that holds
  tracks the album does not own is never merged or renamed.
  - When its title folds to another album or its artist is not the tags' album artist,
    `_shared_moves` moves each of the album's tracks in it on its own (a reparenting edit of album
    and album artist; `reasons` `["shared_container"]`, the container it leaves in `from` and how
    many of its tracks stay in `staying`), bound into the confirmation and moved back by the undo
    like the ignored-tags moves.
  - When it already is the album (title and artist fit) the tracks stay
    (`kept_in_shared_container`; status `kept_in_shared_container` when nothing else is planned;
    `kept_in_shared_container_count`): the other tracks leave through their own albums' moves and
    a later regroup merges it.
  - Without a container of the album's title the moves create the album (`ready`, not
    `target_missing`) and the album's containers that hold nothing else are merged into it after
    the moves; a target titled and credited as the tags takes in the containers the moves create
    (the target's `tracks`; `_merge_new_containers` counts them).
- `refuse` keeps the refusal (`refused`: `shared_container`).
- Tests: `tests/unit/automation/test_v0801_regroup_shared_containers.py`.

</details>

<details>
<summary><strong>Database backups from Plex's logs</strong></summary>

- When `plex_database_folder` is not set or not reachable, `plex_health`'s database-backup check
  falls back to Plex's own logs (`plex_database_backup_fallback`: `plex_logs` (default) or `off`).
- `PlexClient.download_logs` (`GET /diagnostics/logs`, bounded by `MAX_PLEX_LOG_DOWNLOAD_BYTES`)
  and `butler_tasks` (`GET /butler`). `AutomationService._plex_backup_log_status` reads them at
  most once per `plex_database_backup_log_hours` (default 12, 1-168; cached in
  `_plex_backup_log_cache`, the answer then carries `cached`), adds `read_at` and `log_hours`; a
  failed download is status `unknown` with next steps.
- `application/plex_backup_logs.py` (pure: bytes in, a document out):
  - `backup_runs_from_logs(zip_bytes, max_lines=)` opens the zip with bounds
    (`MAX_ARCHIVE_ENTRIES` 2,000, `MAX_LOG_UNCOMPRESSED_BYTES` 256 MiB, `DEFAULT_MAX_LINES`
    2,000,000, `MAX_LINE_BYTES` 64 KiB; stored or deflated entries only), reads only the
    `Plex Media Server*.log` entries line by line, newest first, and groups the database-backup
    lines into runs (`RUN_GAP` 2 h).
  - `backup_status_from_logs` judges the runs in the shape of
    `plex_health.check_database_backups` (`status`, `message`, `next_steps`, `last_good`,
    `last_good_age_days`, `failed_since_last_good`, `max_age_days`) with `source: "plex_logs"`:
    `ok`, `failing` (the newest run failed or never finished; within `IN_PROGRESS_WINDOW` 1 h it is
    still running), `stale` (older than `max_age_days`, from `plex_database_backup_max_age_days`),
    `none` (the Butler task is off or absent) or `unknown`.
  - `redact_log_line` redacts tokens, passwords and secrets; every returned line is redacted and at
    most `MAX_RETURNED_LINE_CHARS` (300) characters. Plex logs local time without a zone; ages
    compare it with this computer's local time.
  - `PATTERNS_VERIFIED` is `True`: checked against a real Plex Media Server 1.43.5 log of a
    Butler run. Each database (library, then blobs) logs
    `[Database backup/<file>] Beginning database backup` (`RUN_START`), one `Captured session N.`
    line per session, `Database backup completed: 0` (`RUN_SUCCESS`) and
    `Butler: backed up your database`; both databases make one run. `RESULT_CODE` reads the number
    after "completed:": anything but 0 fails the run. Plex's wording for a failed copy has not
    been seen, so failures are also recognised by an ERROR/WARN line and the inferred
    `RUN_FAILURE` and `STORAGE_FAILURE` wording.
- Tests: `tests/unit/application/test_v0801_plex_backup_logs.py`,
  `tests/unit/automation/test_v0801_backup_fallback.py`.

</details>

<details>
<summary><strong>Same-name acts: the split offer</strong></summary>

- When the agent-match preview finds a minority act's files under one Plex artist
  (`distinct_act_same_name`), `PlexAgentMismatchOperations._split_offer`
  (`automation/plex_agent_mismatch_operations.py`) offers a reviewer the split: the majority act's
  MusicBrainz artist id written to the majority's files that carry none (preview-bound, never the
  next step). Setting `plex_agent_match_split_offer`: `offer` (default) or `off` (only the split
  note).
- `PlexAgentFileIdsOperations._plan(..., fill_missing_ids)` and `_fill_plan`
  (`automation/plex_agent_file_ids.py`; outcomes `nothing_to_fill`, `names_another_act`) build the
  fill; `SPLIT_OFFER_NOTE` (`automation/plex_agent_same_name.py`) is appended to its message.
- Tests: `tests/unit/automation/test_v0800_same_name_split.py`.

</details>

<details>
<summary><strong>Library root candidates</strong></summary>

- Test & Discover proposes Windows roots from `plex_integration.windows_root_candidates(
  configured, library_roots)`.

</details>

<details>
<summary><strong>Who owns a Various Artists album</strong></summary>

- Without this rule, `plex.sync` would set the track artist as Plex's album artist of a file
  tagged "Various Artists" (`service._plex_album_artist_value`), so each track went into its own
  same-named album under its track artist; the Plex check and the Plex artist repair would then
  treat that split as synchronized and could refile a stray Various Artists item's tracks under
  their track artists.
- `domain/various_artists.py`: `various_artists_tagged(album_artist, compilation)` (a Various
  Artists name in any language, or no album artist and the compilation flag),
  `plex_artist_is_various(title, guid)`, `VA_TAG_AUTHORITIES`, `VARIOUS_ARTISTS_NAMES` (folded),
  `MUSICBRAINZ_VARIOUS_ARTISTS_ID`.
- `application/plex_artist_audit.expected_album_artist(..., compilation=, va_authority=)` returns
  "Various Artists" under `enforce`. Its own default stays `allow_track_artist`, so a caller must
  pass the setting. `InventoryTrack.va_authority` / `.compilation` and
  `read_inventory_index(va_authority=)` carry it to the Plex check, the misfile audit, the Plex
  artist repair and merge.
- `service._plex_album_owner` is the sync's one rule (`compare_plex`, and the artist-unmatch
  container check in `_plex_artist_unmatch_blocker`, which returns `mixed_container`). Under
  `allow_track_artist` it applies `_plex_album_artist_value` (the track artist owns a "Various
  Artists" album; a Various Artists original keeps its album-artist tag).
- `compare_plex` reads the compilation flag of records without an album artist
  (`_plex_compilation_flags`, a memo by size and mtime, at most `_PLEX_COMPILATION_READS` (5,000)
  reads a call) and passes `VARIOUS_ARTISTS_NAMES` as album-artist aliases when the expected album
  artist is Various Artists.
- Setting `plex_various_artists_tag_authority` (`enforce` default, `allow_track_artist`;
  Integrations, `ui/plex_check_settings.py`); informationals in `ui/setting_details/plex_check.py`.
- Test: `tests/unit/domain/test_v0789_various_artists_rules.py`.

</details>

<details>
<summary><strong>The Plex check</strong></summary>

- Rules (`application/plex_check.py`, no I/O): `CheckSettings` (with `va_tag_authority`),
  `names_related`, `misfile_verdict(..., compilation=, va_tag_authority=)` (`MISFILE_REASONS`),
  `part_analysis` (stale parts, shared items), `album_splits` (`album_unit_key`: folder, album
  title identity, the album artist `plex.sync` files under), `classify(va_split=)` (`STATUSES`
  precedence), `name_issues`, `FolderEvidence`, `folder_suggestions`, `folder_summary`.
- `misfile_verdict` returns `va_split` first for a Various Artists album's track under a
  non-generic Plex artist; `is_generic` / `is_various` accept every Various Artists name;
  `STATUSES`, `RESYNC_STATUSES` and `DEFAULT_RESYNC_STATUSES` include `va_split`.
- Operations (`automation/plex_check_operations.py`, `PlexCheckOperations` behind
  `AutomationService._plex_check()`):
  - `check` (`plex.check`): bulk path resolution with
    `db.inventory_path_history.resolve_inventory_path` for former paths, then `compare_plex`,
    fresh `list_tracks_by_rating_keys`, `_part_holders` folder queries, `read_albums` and the
    optional `_sibling_members`; it reads compilation flags (`compilation_flags`,
    `MAX_COMPILATION_READS`) and reports `va_split_count` and `compilation_flags_read` /
    `compilation_flags_unread`;
  - `preview_resync` / `execute_resync` (`plex.check.resync.preview` / `.execute`): the
    confirmation is a digest of the paths, the fields and the re-sync settings, with no re-check
    at execute; both run on the engine `resync_paths`, which the bulk restore's Plex re-sync also
    uses. `application/plex_sync_reply.py` checks the reply against the requested paths.
    Repeated failures for one song count once. `remaining_batches` lists failed, unconfirmed
    and unstarted paths. Only the other paths contribute to `synchronized_paths_count` and
    the optional follow-up check. A wholly failed reply follows the batch failure policy.
  - `misfiled_audit`: `list_artists`, `list_artist_membership`, `list_track_membership`,
    `PlexClient.list_artists_added_since`; `read_inventory_index` for tags and Various Artists
    originals;
  - `diagnose_folders`: `_folder_evidence` (local files, attributes against siblings,
    `.plexignore`, one tail query of the folder below the mapped root, the parent's tracks,
    per-file title queries).
- Interfaces: `PlexCheckStatus` and the MCP `statuses` include `va_split`.
- Settings `plex_check_artwork`, `plex_check_follow_renames`, `plex_check_va_originals_correct`,
  `plex_check_misfile_similarity`, `plex_check_album_siblings`, `plex_check_resync_batch_size`,
  `plex_check_resync_pause_seconds`, `plex_check_resync_max_paths`,
  `plex_check_resync_not_in_plex`, `plex_check_resync_verify`; desktop `ui/plex_check_settings.py`
  (Integrations, below the album-split row); informationals `ui/setting_details/plex_check.py`;
  reference rows in `ui/documentation_business_logic.py`.

</details>

<details>
<summary><strong>Various Artists leftovers in the sync</strong></summary>

- `domain/plex_album_duplicates.decide_group(various_artists_folder_proof=)` with
  `one_folder_various_artists` (proof `one_folder_various_artists_tags`; the Various Artists
  spellings form one cluster), set by `PlexAlbumDuplicateAuditor(various_artists_folder_proof=)`
  from `_plex_album_split_repair` under `enforce`.
- `PlexAlbumSplitRepair.merge_leftovers(moves, folders=, merge=)` (`VARIOUS_ARTISTS_LEFTOVER`,
  `LEFTOVER_REASONS`) and `service._merge_plex_various_artists_leftovers` (the preview
  comparisons' pre-edit parents of the reparented Various Artists tracks, with the tracks'
  current parents read again) run in `_execute_plex_sync` after the split repair; result field
  `various_artists_leftovers`.

</details>

<details>
<summary><strong>Various Artists split repair</strong></summary>

- `automation/plex_va_split_operations.py` `PlexVariousArtistsSplitOperations`: `audit` (a
  ten-minute module snapshot), `preview`, `execute` / `_repair_batch` (through
  `preview_plex_sync` + `execute_plex_sync(allowed_fields={artist, album_artist, album})`, with
  the Plex check before and after), `journal`.
- `domain/various_artists_splits.py`: `SplitFact`, `SplitUnit`, `group_splits`, `album_summary`,
  `select_units`, `counts`.
- Operations `plex.various_artists_splits.audit`, `.repair.preview`, `.repair.execute`,
  `.journal`; journal `RepairJournal` over `VA_SPLIT_SPEC` (see [Database, migrations and
  retention](database.md)).
- Desktop: Duplicate albums' check box **Also find Various Artists albums that Plex splits** and its
  chip **Various Artists splits** (`AlbumDuplicatesTool`). The ticked folders go to
  `.repair.preview` as `folders`.
- `execute` drops the kept album catalog after every batch: filing joins albums in Plex.
- Test: `tests/unit/automation/test_v0789_va_splits.py` (the read-only `plex_fakes.FakePlex` and
  the album-split tests' `SplittingPlex`).

</details>

<details>
<summary><strong>Various Artists consolidation and its sort title</strong></summary>

- `domain/various_artists.plan_consolidation(items, primary=, only=)`;
  `automation/plex_various_artists_operations.PlexVariousArtistsOperations` (a
  `PlexArtistMergeOperations`): `preview_consolidation` / `execute_consolidation` (journal class
  `various_artists`, kind `merge`; verified by the moved tracks' `grandparentRatingKey` through
  `list_tracks_by_rating_keys`, not by the primary's whole membership). Operation
  `plex.artists.various.consolidate.execute`.
- `after_sync` (`list_artists_added_since`) runs from `AutomationService.execute_plex_sync` when
  `_plex_sync_names_various_artists` finds a Various Artists tag among the synced files (setting
  `plex_various_artists_after_sync`, default true; Integrations,
  `ui/plex_artist_repair_settings.py`). It acts only on items a sync created, and fixes their sort
  title in the same consolidation.
- Sort title: `_bound_preview` reads the primary even with nothing to merge and plans
  `retitle_sort` (`title_sort`, `title_sort_lock`, `title_lock`, `from`) when the primary is
  titled Various Artists but Plex shows another sort title. It joins the confirmation id only when
  planned (other ids are unchanged); `kind` is `merge` or `title_only`.
- `_consolidate` skips the merge request when there are no duplicates, journals the step
  `retitle_sort` (the STARTED `details.kind` stays `merge`; `consolidation` is `merge` /
  `title_only`, so Undo reports it not undoable) and verifies with `_verify_various_sort`
  (through `_sort_title_shown`: Plex omits a sort title equal to the title).
- Tests: `tests/unit/automation/test_v0785_various_artists.py` (a Plex fake with added times),
  `tests/unit/automation/test_v0786_various_artists_sort.py`.

</details>

<details>
<summary><strong>Rescanning removed copies' folders</strong></summary>

- `automation/plex_removed_folders.PlexFolderRescan` (`AutomationService._plex_folder_rescan()`):
  `run(paths, kind="removed"|"restored", covered=, origin=, is_cancelled=)` never raises.
  - Folders are deduplicated (casefold; a folder inside another is covered; a missing folder scans
    through its nearest existing parent below the saved roots and `plex_windows_root`).
  - It scans through `_run_plex_mutation(client.scan_directory)` with the sync's one
    `scan_library` fallback, waits with `_wait_for_plex_scan` and a `_PlexConvergenceProbe` over
    the paths, then re-checks `list_tracks_for_paths(allow_catalog_fallback=False)` at
    `verify_delays_seconds`; workflow activity `plex_sync` STARTED / COMPLETED.
- Callers: `DuplicateCopyOperations.execute(rescan_removed_folders=True)` (covered:
  `_folders_scanned_by(plex_sync, kept_paths)`); `BatchedOperations.execute_duplicates` (passes
  False per batch, one run after the last batch); `execute_library_delete(rescan_plex=True)` (the
  duplicates removal's `_remove` passes False); `BatchedOperations.execute_restore`
  (`kind="restored"`, before the resync).
- Why: `_plex_scan_roots` keeps only scan roots that hold a synced record, so the kept copies'
  sync never scans the removed copies' folders.
- Test: `tests/unit/automation/test_v0786_removed_folder_rescan.py` (`ScanningPlex`: the
  playlist-carry fake with Plex's folder scan and its empty-trash setting).

</details>

<details>
<summary><strong>Plex health and database backups</strong></summary>

- `application/plex_health.py`: `TRACKER` (one `PlexAvailabilityTracker` per process, configured
  by `AutomationService.__init__` with the data folder). `plex_integration._observed` wraps every
  transport call (`_request_bytes`, `artwork_bytes`, `set_item_artwork`) and calls
  `observe_answered` / `observe_unavailable`: any HTTP answer but 429/502/503/504 ends an outage;
  a timeout, a refused or reset connection or HTTP 429/502/503/504 starts or extends one. The
  state is saved in the data folder on each change, so an outage that outlives a restart keeps
  its start. `snapshot` says `ok`, `unavailable` (`long_outage` after
  `plex_outage_alert_minutes`) or `unknown`.
- `check_database_backups` lists Plex's `Databases` folder (`plex_database_folder`, machine-local,
  as this computer reaches it) and judges the scheduled backups
  (`com.plexapp.plugins.library.db-YYYY-MM-DD`): `failing` (backups after the last good one are
  empty or left as `-tmp`), `stale` (older than `plex_database_backup_max_age_days`), `none`,
  `unreachable` or `ok`. Read-only.
- `service._plex_health_summary` (background refresh, `plex_health_check_minutes`),
  `_plex_health_document`, `plex_status`'s `available` / `health`. Setting
  `plex_database_backup_check`.

</details>

<details>
<summary><strong>Agent matches that name another act</strong></summary>

- `PlexClient.read_agent_identities` (`includeGuids`) and `match_candidates`
  (`/matches?manual=1`); `domain/plex_agent_mismatch.judge`;
  `automation/plex_agent_mismatch_operations.py` (`plex.artists.agent_mismatch.audit` /
  `.preview` / `.execute` / `.undo` / `.journal`).
- Journal `plex_agent_match_events` (`db/plex_repair_journal.PLEX_AGENT_MATCH_SPEC`): one entry per
  Plex artist whose agent match named another act of the same name. `STARTED` (with the guid,
  title and MusicBrainz id it had) -> `FIXED` (unmatched or matched to the right agent entry, read
  back), `UNVERIFIED` or `FAILED`; `FIXED` / `UNVERIFIED` -> `UNDONE` or `UNDO_FAILED` (`.undo`
  matches the artist to its old guid again).
- The override: `_OVERRIDABLE`, `_file_records`, `_weigh_candidates`, `_identity_doubt`,
  `_with_file_ids` (an instance method); `_confirmation` binds `overrides_verdict` and the
  contradicting paths; `_identity_document` marks blind candidates `unknown`.
  `domain/plex_agent_identity.py` (`weigh`, `doubt`, `FilesContext`); `PlexMatchCandidate.summary`.
- File ids: `automation/plex_agent_file_ids.py` (`plex.artists.agent_mismatch.file_ids.preview` /
  `.execute` / `.undo`) writes release-ids decisions through `IsolatedMetadataWriter` and undoes
  through `ReleaseIdOperations.undo`; it takes `include_paths`, and the module-level
  `identifier_write_plan` builds every identifier write.
- Settings: `plex_agent_mismatch_detection`, `plex_agent_mismatch_fix`,
  `plex_agent_mismatch_min_files`, `plex_agent_match_file_ids`, `plex_agent_match_identity_check`,
  `plex_agent_match_reviewer_override`.

</details>

<details>
<summary><strong>Same-name acts and catalog titles</strong></summary>

- `automation/plex_agent_same_name.py`: `SameNameActCheck` (the per-file check; lookups made once
  per id and kept), `FileContext`, `partition`, `SPLIT_NOTE`.
- `domain/plex_agent_identity.judge_file_act`, `catalog_titles_found`, `FileActCheck`;
  `MusicBrainzArtistProfileGateway.catalog_titles` (cache prefix `artist-catalog-titles:v1:`).
- Settings: `plex_agent_match_same_name_acts`, `plex_agent_match_catalog_titles`.

</details>

<details>
<summary><strong>Joint-credit MusicBrainz ids</strong></summary>

- Plex matches an album by its MusicBrainz album-artist id, so a joint credit ("Eric Burdon & War")
  whose ids name one member is filed under that member after every re-sync.
  `domain/joint_credit_ids.py` and `automation/joint_credit_ids.py` (`JointCreditIdsOperations`):
  `library.joint_credit_ids.audit` (read-only; files whose album artist joins two or more acts
  with fewer ids than acts; `single_act`, `id_names_one_member`, `unverified`), `.preview` (1-256
  files; the full credit's ids from a reviewer's `member_ids`, the stored recording payload, then
  the release's or recording's artist credit), `.execute`, `.undo`.
- `MusicBrainzArtistProfileGateway.artist_credit` (cache `artist-credit:v1:<entity>:<id>`; asked
  online under `joint_credit_ids_lookups` = `cached_then_lookup`);
  `plex_check_operations._joint_credit_diagnoses` (setting `plex_check_joint_credit_ids`).

</details>

<details>
<summary><strong>Regrouping albums Plex split</strong></summary>

- `automation/plex_regroup_operations.py` (`units`, `target`, `preview`, `execute`,
  `after_resync`, `journal`, `undo`; `plex.regroup.preview` / `.execute` / `.undo` / `.journal`):
  one regroup per album the tags name whose tracks Plex kept in other containers.
  `plex_check_operations._enrich_splits` and `resync_paths`' `not_in_plex_after_scan` / `regroup`;
  a tranche's Plex step regroups too.
- Journal `plex_regroup_events` (`plex_repair_journal.REGROUP_SPEC`): `STARTED` (before the merge,
  with every container's rating key, title, artist, year, guid and tracks) -> `MERGED` (a later
  `plex.check` finds the tracks in the album), `UNVERIFIED` or `FAILED` (Plex refused);
  `UNDONE` / `UNDO_FAILED` for the undo.
- Settling: `PlexRegroupOperations._settled(verify, client, settings)` wraps `_verify` and
  `_verify_moves`; `SCAN_WAIT_SECONDS` bounds the activity wait (settings
  `plex_regroup_verify_attempts`, `plex_regroup_verify_delay_seconds`).
- Settings: `plex_regroup_after_write`, `plex_regroup_scope`, `plex_regroup_missing_album`.

</details>

<details>
<summary><strong>Tracks whose tags Plex ignored</strong></summary>

- `plex_regroup_operations.ignored_tags`, `RegroupUnit.moves`, `_moves` / `_execute_moves` /
  `_merge_new_containers` / `_verify_moves` / `_undo_move`;
  `plex_check_operations._ignored_tags_document`; the tranche's `plex_ignored_tags`. Setting
  `plex_regroup_ignored_tags`.

</details>

<details>
<summary><strong>The post-scan sweep</strong></summary>

- `automation/plex_scan_sweep_operations.py`: `PlexScanSweepOperations.preview` / `execute` /
  `tick` (`plex.post_scan_sweep.preview` / `.execute`); `PlexScanSweepMonitor`, started by
  `start_update_scheduler`, keeps its state in the `app_settings` document
  `plex-post-scan-sweep-v1`; `AutomationService._may_sweep_plex` gates it. Setting
  `plex_post_scan_sweep`.

</details>

<details>
<summary><strong>Partial album consolidation</strong></summary>

- `application/plex_album_duplicates.folder_parts(details)` joins containers that share folders;
  `PlexAlbumDuplicateAuditor.analysis_of(group, members)`; `PlexAlbumDuplicateOperations._parts` /
  `_plan_parts`; entries carry `part` and `held_cross_folder`; `_verify(..., part=)` checks
  `part_merged`.
- `scope` (`group` / `same_folder`) on `plex.album_duplicates.consolidate.preview` and `.execute`
  in every interface. Setting `plex_album_consolidation_mixed_groups`.

</details>

<details>
<summary><strong>The Plex tail after Apply</strong></summary>

- `automation/plex_batch_memory.py`:
  - `KeptDifferences` on `_PlexScanWatch`: noted in `_automatic_plex_after_apply`, filtered by
    `_plex_kept_candidates` in `_plex_regroup_pass`, so a sync does not retry a difference Plex
    kept (`plex_retry_kept_differences`; the tranche's Plex step still checks and re-syncs it).
  - `DeferredRechecks` / `DEFERRED_PLEX_RECHECKS`: set by `TrancheOperations._write_planned`
    through `_deferral`, read in `_execute_full_auto_in_scope`. Under `tranche_plex_rechecks` =
    `per_run`, `AutomationService._planned_run_delayed_rechecks` runs at the end of
    `BatchedOperations.execute_full_auto`; under `plex_step`, `TrancheOperations._settle_deferred`
    runs in `_step_plex` (it waits one settle delay after the latest Plex verdict of a batch that
    deferred its re-checks, then forgets the renamed files' cached Plex identities).
- `_PlexScanWatch.lanes_finished_at` and `_delayed_plex_rechecks(verdict_at=)`;
  `_plex_recheck_delay_seconds()` (the class attribute overrides `plex_recheck_delay_seconds`).
- `_wait_for_plex_scan(activity_converges=)` and the Artist wait's `follow_activities`
  (`plex_artist_wait` = `follow_activity`).
- `_mark_shared_poster_uploads` sets `artwork_upload_shared` on an item (`plex_poster_upload` =
  `once_per_album`: one upload of the album's canonical cover).
- `_update_resolved_plex_comparisons` runs on a pool with `_plex_reparent_phases`.

</details>

<details>
<summary><strong>Field-scoped re-syncs</strong></summary>

- `tranche_operations.plex_field_scope`: the fields a written item's Plex re-sync may publish,
  from its receipt (a held row's cover-only write: its cover; a preserved release: its title and
  artist, and the date it wrote when dated from its original release; None: every field), the same
  scopes as Full Auto's own sync (`release_preserved_scopes`).
  `PlexCheckOperations.resync_paths(field_scopes=)` / `_resync_scoped` apply them.

</details>

<details>
<summary><strong>Decided Various Artists tags</strong></summary>

- `application/various_artists_decisions.py`: `decided_paths` (applied candidates naming Various
  Artists or carrying `VA_ORIGINAL_MARKER`, Review decisions with `VERIFIED_AS_IS_REASON`),
  `convention_albums`, `NEEDS_RESEARCH_NOTE`.
- `plex_artist_audit.read_inventory_index(va_scope=, convention_albums=)` sets
  `InventoryTrack.va_decided`; `expected_album_artist(va_decided=)`;
  `plex_check.misfile_verdict(va_decided=)` returns `va_needs_research`,
  `classify(va_needs_research=)`, `CheckSettings.va_scope`.
- `PlexVariousArtistsSplitOperations`: `SplitFact.decided`, the snapshot's `research_units` and
  `scope` (the snapshot key includes the scope and the convention albums), `research_counts`.
- `service._plex_va_undecided_paths` keeps `compare_plex` from moving an undecided track
  (`various_artists_undecided`).
- Settings `plex_various_artists_split_repair_scope`, `plex_various_artists_convention_albums`
  (desktop `PlexCheckSettingsGroup.va_scope` / `.va_convention`).

</details>

<details>
<summary><strong>The misfile rule for Various Artists tags</strong></summary>

- `application/plex_check.misfile_verdict`: under a generic Plex artist,
  `various_artists_tagged(album_artist, compilation)` under `enforce` gives
  `various_artists_tags`; `PlexCheckOperations.misfiled_audit` reads the flags of every file
  without an album artist.

</details>

<details>
<summary><strong>Release billing</strong></summary>

- `artist_name_release_billing` = `release_credit` (*Act billed shorter than Plex*): an act a
  release bills by a shorter name than its Plex artist keeps that billing.
  `spelling_splits.is_billing_form` with `keep_billing` through `credit_spelling` and
  `album_spelling`; the audits (`release_billing_kept`); the Plex check
  (`CheckSettings.release_billing`); sync and `plex_artist_repair` (relation `billing`).

</details>

<details>
<summary><strong>Spelling splits</strong></summary>

- `domain/spelling_splits.py` (pure: `spelling_key`, `spelling_differences`, `classify_split`,
  `joint_credit_acts`, `is_act_billing` for the Plex check and the spelling audit).
- `automation/spelling_split_operations.py` (`SpellingSplitOperations`;
  `library.spelling_splits.audit`, `.rewrite.preview`, `.rewrite.execute`): `_live` reads
  `plex_check` items' `differences` and `album_differences`, `_stored` the tranche items'
  `detail.plex.differences`, `_current_only` drops stale fields; look-alike album spellings are
  repaired (`lookalike_repair`); the rewrite follows the release title
  (`spelling_splits_authority`).

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Duplicates](duplicates.md) · Next: [Library audits](library-audits.md)
