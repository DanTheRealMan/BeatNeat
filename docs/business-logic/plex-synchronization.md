# Plex synchronization

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Lossless conversion and file formats](lossless-conversion-and-file-formats.md)

Plex shows what the files' tags say only after it rescans them, and it files tracks by its own
rules: one album per folder, artists by name, and a new album for every track a metadata edit moves.
BeatNeat compares each written file with Plex, sends the fields that differ, uploads the cover,
waits for Plex's scans, and then repairs what Plex filed wrongly. The sync itself never changes a
media file.

- **Start with** [Settings and the sync flow](#settings-and-the-sync-flow), [Full Auto and
  Plex](#full-auto-and-plex-automatic-mode) and [The Plex check](#the-plex-check) for what happens
  after a write and how to verify it.
- **For every rule,** the later subsections cover each repair (posters, artist names and items,
  agent matches, duplicate albums, splits, the regroup, Various Artists albums, playlists) and
  Plex's health.

> [!IMPORTANT]
> A Plex failure never rolls back a committed media write; it is recorded separately. Plex
> synchronization changes only Plex. The few repairs here that write files (the artist-name
> unification, the agent-match id rewrites) go through the metadata transaction: journal, verified
> backup, verification and Undo.

<a id="plex-synchronization"></a>

## Settings and the sync flow

A sync resolves each file to its exact Plex item, compares the fields and the cover, sends the
changes, verifies them and asks Plex to scan only the affected folders.

```mermaid
flowchart LR
    A["Resolve exact paths<br/>64-path waves × 8 reads<br/>30-day identity cache"] --> B["Compare fields + perceptual cover hash"]
    B --> C{"plex_sync_mode"}
    C -->|manual| D["Preview table → confirm"]
    C -->|prepare| P["Changed songs → Home → compare again"] --> D
    C -->|automatic| E["After every committed Apply"]
    D --> F["Update + lock changed fields<br/>≤ 8 adaptive writes"]
    E --> F
    F --> G["Upload one best cover per album parent<br/>(≤ 10 MB; larger: a JPEG copy)"]
    G --> H["Verify: poll 0.5 → 4 s, one bounded retry"]
    H --> I["Scan only affected roots (≤ 300 s)"]
```

| Setting | Values | Behavior |
|---|---|---|
| `plex_enabled` | on / off (default off) | Enables comparison and sync |
| `plex_server_url`, `plex_credential_ref`, `plex_library_key` | URL, `keyring:beatneat/plex`, discovered key | Connection; a sync needs a passed test: **Test & Discover**, or the next **Compare** of Sync to Plex, which tests them first |
| `plex_windows_root`, `plex_server_root` | paths | Windows ↔ Plex-host path mapping (one unambiguous QNAP alias allowed) |
| `plex_sync_mode` | `manual` (default) · `prepare` · `automatic` | Manual leaves the comparison to you. Prepare compares committed songs, including Undo, and waits for approval in Sync to Plex. Automatic sends differences after Apply and Full Auto. File Undo restores only linked, unchanged Plex fields and keeps earlier locks. |
| `plex_refresh_metadata` | on (default) · off | On: update and lock changed fields and upload a different cover directly; off: no edit and no cover upload (not even the verification's retry), rely on a Plex scan |
| `plex_empty_field_policy` | `preserve_plex` (default) · `review_plex` · `clear_plex` | Blank media field: keep Plex value · report it as a suggestion · clear only Album/Date |
| `plex_playlist_carry` | on (default) · off | A renamed, replaced or removed file's static playlist entries go to its successor's Plex item at the same place ([playlists](#playlist-carry-0745)) |
| `plex_read_retry_attempts` | 4 (default) · 1-10 | A Plex read Plex did not answer is sent again, this many times in all ([busy Plex](#plex-read-retry-0758)); 1 sends each read once |
| `plex_read_retry_seconds` | 120 s (default) · 0-900 | One operation's retry window from its first unanswered read; afterwards its unanswered reads fail at once; 0 never retries ([busy Plex](#plex-read-retry-0758)) |
| `plex_scan_progress_wait_seconds` | 120 s (default) · 0-900 | A batch writer's wait for Plex to index the files it renamed (the artist-name unification, Full Auto and the duplicate removals) goes on past its five-minute bound for as long as Plex indexed one of them within this many seconds; 0 keeps the bound ([scans and waits](#batch-plex-lookups-0759)) |
| `plex_scan_wait_max_seconds` | 1800 s (default) · 300-7200 | The longest such an extended wait goes on in all ([scans and waits](#batch-plex-lookups-0759)) |
| `plex_scan_end_on_activity` | on (default) · off | A Plex scan wait also ends once Plex's activity list shows no scan of the library for 6 s, instead of waiting for the refreshing flag a busy library keeps set ([scans and waits](#plex-scan-activity-0769)); the bounds above still apply |
| `plex_scan_parent_min_siblings` | 3 (default) · 0-64 | This many sibling folders of one parent needing a scan are scanned through the parent once; 0 scans each folder ([scans and waits](#plex-scan-activity-0769)) |
| `plex_scan_parent_max_subfolders` | 40 (default) · 2-500 | Only a parent with at most this many subfolders is scanned instead ([scans and waits](#plex-scan-activity-0769)) |
| `artist_unify_plex_sync_all_fields` | on (default) · off | The artist-name unification's own Plex sync also sets title, date and artwork from the files it wrote, not only artist, album artist and album ([artist names](#artist-names)) |
| `artwork_plex_source_enabled` | on / off (default off) | Use artwork already on the exact Plex track as a source, only for a Plex album of the candidate's title and act, never the file's own cover ([library covers](artwork-and-covers.md#contextual-artwork-0735)) |
| `plex_artist_repair_lock_titles` | on (default) · off | A repaired artist item's title (and a sort title it sets) is locked, so the agent's refresh keeps it ([artist items](#plex-artist-repair-0762)) |
| `plex_artist_repair_unmatch_contradicting` | on (default) · off | Before an item holding only another act's tracks is named after them, its agent match (which names the other act) is removed; off keeps it ([artist items](#plex-artist-repair-0762)) |
| `plex_artist_repair_refile_tracks` | on (default) · off | Tracks under an item that names another act are re-filed by their tags; off only reports them ([artist items](#plex-artist-repair-0762)) |
| `plex_artist_repair_joint_credits` | `leave` (default) · `refile` | Tracks of a joint credit sharing an act with the title ("Lil Peep & XXXTENTACION" under "Lil Peep") stay, or are re-filed like any other act ([artist items](#plex-artist-repair-0762)) |
| `plex_artist_merge_require_canonical_tags` | on (default) · off | A duplicate artist item merges into the artist's primary item only when every one of its tracks carries the canonical spelling as album artist (Plex groups tracks by that tag and could split the others off again); off merges the artist's tracks under another spelling too ([merging artist items](#plex-artist-merge-0763)) |
| `plex_artist_merge_agent_match_canonical` | on (default) · off | When the artist-name authority has no canonical spelling (`identity_needs_decision`) and exactly one of the artist's duplicate items is agent-matched while the others hold only its tracks, that item's title is the canonical spelling (`canonical_source` `agent_matched_item`); off refuses such artists ([merging artist items](#plex-artist-merge-agent-0765)) |
| `plex_artist_merge_multi_match_spelling` | `musicbrainz` (default) · `most_tracks` · `review` | When two or more of the artist's duplicate items are agent-matched under different spellings: the title matching the artist's stored MusicBrainz name (`musicbrainz_name`), the title of the agent-matched item with the most of the artist's tracks (`most_tracks`), or no automatic spelling; no agreeing title, several MusicBrainz artists or a tie leave it for review ([merging artist items](#plex-artist-merge-multi-0768)) |

The settings of the later repairs (the check, posters, agent matches, the regroup, Various Artists
albums, health) are listed in their subsections.

## Finding each file in Plex

A comparison binds each file to exactly one Plex item by its path. Lookups are batched by folder and
by new items, and a near match is never another file.

<details><summary>How each file is found in Plex, rule by rule</summary>

| Rule | Behavior | Governed by |
|---|---|---|
| A normalized path match is never another file | Path matching tolerates letter case, display punctuation (a U+2019 apostrophe, a U+2010 hyphen) and the QNAP volume alias, because Plex and Windows spell one file differently. An exact spelling always wins, and a normalized match is refused when the Plex item's own path, mapped back to Windows, is another file that still exists in the folder. Example: a renamed "-Copy(1)" duplicate whose name differs from the untouched original only by a typographic apostrophe ("Spoon - Don’t You Evah" next to "Spoon - Don't You Evah") stays *not in Plex* until a folder scan finds it; bound to the original's item, every sync would overwrite the original's album and date and report *synchronized*. A genuinely renamed file (old name gone) still matches its old item until Plex rescans. Cached path identities follow the same rule, and cross-file entries in an older cache are dropped at the first lookup. Repeated and trailing spaces are part of a path and are never folded: "Weird Al Yankovic -  White And Nerdy.mp3" (two spaces) is not the one-space name | `plex_windows_root`, `plex_server_root` |
| A missing track is not searched for again and again | A track Plex has not indexed would make every comparison page the whole Plex catalog (60-70 s on a large library), and one sync compares 15-25 times while it waits and verifies. After one complete lookup misses, the same path is looked up by its exact path only for 10 minutes, or until BeatNeat asks Plex to scan | — |
| One query per album folder | Plex's `file=` filter is a case-insensitive substring match over every media part, so each track lookup costs Plex a pass over the whole library (about 4 s while it scans), whatever it asks for. Files that share a folder with another requested file are looked up with one query for the folder (its trailing `/` included, one page of 2,000 tracks); of its tracks only those whose path is a requested file's (exactly, or in letter case and Unicode normalization) are candidates, and every path it does not resolve keeps its own exact-path query. A 255-file release-id batch in 3 folders costs 9 queries instead of 255 | — |
| New items, one listing | Plex indexes a renamed file as a new item, with a rating key above every key that existed before. A batch writer reads the library's highest track key before it writes (`sort=id:desc`, one row); every comparison of its sync binds a path the cached identities do not resolve to the one item created since that holds exactly its spelling (NFC, letter case kept: no folding, never two holders), from one listing of the new items, newest first, 500 per page, at most 4,000. That is the evidence a cached identity carries; every other path keeps the exact-path, title and catalog lookups. A listing that fails or is not in descending order only costs its page | — |
| An artist's albums are the catalog's | Every reader of an artist's albums (the duplicate-album check after a release-id batch, the consolidation preview and its verification, the album split check after a sync or unification, the unification's Plex artist merges) reads the artist's album containers from the section listing filtered by the artist (`type=9&artist.id=`, one indexed request, 0.03-0.07 s): exactly the containers the library catalog lists under the artist. The artist's `/children` listing is not used: it leaves out compilations and live albums (Plex files them under other hubs; every left-out album carries Plex's Subformat "Compilation", agent matches and the `tv.plex.agents.none` containers of reparenting edits alike, and Plex reclassifies albums, so what `/children` shows changes). Reading it would let a consolidation plan miss containers or list groups the preview then refuses, hide a split of a compilation container, and make an artist whose albums are all compilations look like an artist without albums. A listing that contains another artist's album fails closed | — |
| Exact credits by identity | The exact track-artist check after a sync reads the tracks the sync just resolved by their cached identities (fresh reads by rating key, 64 per request, each exact path re-checked); only files without one are looked up by path | — |
| The path-identity cache file | It is written only when an identity is new or changed, or its expiry is a day stale, so a sync does not rewrite a large cache file on every comparison | — |

</details>

<a id="plex-read-retry-0758"></a>

## When Plex is busy: unanswered reads

Right after a batch write Plex rescans the changed files, and a heavy read (a track query, for
example) can then stay unanswered past the 10 s timeout while `/identity` still answers within
milliseconds. Reads are retried within a window; writes are never sent twice.

| Rule | Behavior | Governed by |
|---|---|---|
| What "unavailable" means | The error names it: `Plex server is unavailable (no response within 10 s).`, `(connection refused)`, `(connection reset)`, `(incomplete response)`, `(connection failed)`; HTTP 429/502/503/504 keep their `Plex rejected the request with HTTP 503.` message. All of them are `PlexUnavailableError` (cause `timeout`, `connection_refused`, `connection_reset`, `incomplete_response`, `connection_failed`, `http_429`...) | — |
| Reads are retried, writes never | A read (a JSON `GET`: tracks, albums, artists, playlists, status) Plex did not answer is sent again after 2, 4, 8 and at most 15 s, up to `plex_read_retry_attempts` sends in all. A refused request (HTTP 401, 404, 500) or an unreadable answer is not sent again; nothing that changes Plex (an edit, an artwork upload, a merge, a scan request) is ever sent twice. Each operation has its own window of `plex_read_retry_seconds` from its first unanswered read: no retry starts after it, and its later unanswered reads fail at once (a breaker for the rest of that operation). The parallelism of the reads and the write coordinator's adaptive limit stay as they are | `plex_read_retry_attempts`, `plex_read_retry_seconds` |
| A batch's Plex step that still fails | The release-id repair's duplicate-album check reports `unavailable` (Plex did not answer, after the retries) or `failed`, with the batch's written `files`, `cause`, `attempts`, `plex_reads` and `retry`/`next_action` `plex.album_duplicates.audit` (it reads the whole library, so it covers these files). The artist-name unification's post-write sync reports the same, with `retry` = `plex.sync.preview` then `plex.sync.execute` and exactly that sync's arguments (`paths`, `fields`, `scan_roots`, `scan_required`), which also carries the files' waiting playlist entries. The committed files are never affected | — |

<a id="batch-plex-lookups-0759"></a>
<a id="plex-scan-activity-0769"></a>

## Scans and waits

After a batch writes (Full Auto's Plex stage, `plex.sync`, the artist-name unification, the
duplicates removal), Plex scans the folders of the changed files and the sync waits until Plex has
indexed them. The wait ends as soon as the files are indexed or Plex has finished scanning, and goes
on past its bound while Plex is still making progress.

Why: Plex runs a batch's folder scans one after another, a few seconds each, so a batch with 100
renamed folders needs longer than a five-minute bound; a busy library keeps its `refreshing` flag
set for minutes after the scans finished; and a file Plex never indexes keeps the convergence probe
pending. A wait on the flag alone therefore runs to its bound and then asks for a full-library scan
while Plex is still indexing.

| Rule | Behavior | Setting |
|---|---|---|
| Renamed files are not looked up before their scan | The sync's preview gives the files the batch renamed no `file=`, title or catalog lookup (they are reported *not in Plex*, `lookup` `pending_discovery`) when its targeted scan covers their folder; an identity or a new item still resolves them. Path-stable files are compared as usual | — |
| The wait watches the new items | While Plex scans, the wait probes every pending file with one new-item listing every 6 s instead of up to 64 exact-path queries; a file counts only when exactly one new item holds exactly its path. A file Plex indexed into an older item stays pending until the scan settles or the bound | — |
| The wait goes on while Plex indexes | A batch writer's wait goes on past the five-minute bound for as long as Plex indexed one of its files within `plex_scan_progress_wait_seconds`, up to `plex_scan_wait_max_seconds` in all; without progress the bound, the resolution and the one full-library fallback apply. Full Auto (its Plex lanes, from the watermark read when the batch starts), the duplicate removals (the kept copies' sync) and the artist-name unification read the library's highest track key before they write, so their syncs bind new items and their waits go on this way; a manual `plex.sync` keeps the bound | `plex_scan_progress_wait_seconds`, `plex_scan_wait_max_seconds` |
| Plex has finished | While the flag is set, the wait also reads Plex's activity list (`GET /activities`) and ends once it has listed no scan of the library (`library.update.section` for its section) for 6 s; a scan this batch requested that Plex has not listed yet counts as starting for up to 20 s. A brief gap between queued folder scans does not end it. Each batch's later waits (the regroup settle) know the scan finished. The Artist-refresh wait still waits for the agent refresh | `plex_scan_end_on_activity` |
| Only where Plex reports scans | The activity list is trusted only after this server has seen Plex list a scan of the library; before that, with a Plex whose list fails, and with the setting off, the flag alone decides. `plex_scan_progress_wait_seconds` and `plex_scan_wait_max_seconds` remain the longest waits | |
| Sibling folders | When at least `plex_scan_parent_min_siblings` folders of one parent need a scan, the parent is scanned once instead (repeatable upward); never a saved library root, the Plex root or a folder above them, and only a parent with at most `plex_scan_parent_max_subfolders` subfolders (counted on the share at execute). The confirmed sync binds the policy; the folders it names stay the same | `plex_scan_parent_min_siblings`, `plex_scan_parent_max_subfolders` |
| Reported | `scan_wait_activity_done_count` (waits ended so), `scan_folder_count` (folders confirmed), `targeted_scan_count` (scan requests sent) and `scan_parent_merges` (`parent`, `folders`, `subfolders`) in every Plex sync result | |

## Full Auto and Plex (automatic mode)

With `plex_sync_mode` = `automatic`, Full Auto synchronizes Plex while it writes: path-stable tracks
in background waves, renamed tracks after the last write with one scan per folder, then a regroup
and delayed re-checks of metadata and posters.

```mermaid
flowchart LR
    W["Track written<br/>(path unchanged)"] --> V{"≥ 12 finished<br/>and no wave running?"}
    V -->|yes| BG["Background wave:<br/>update + lock, no scan"]
    V -->|no| W
    L["Last write"] --> PS["Final path-stable lane"] & RN["Renamed lane:<br/>one scan per folder"]
    RN --> RG["Wait for the scan to settle (≤ 120 s)<br/>compare again · repair misfiled tracks"]
    RG --> DL["After 45 s: compare again<br/>(≤ 2 rounds), then poster re-check"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Repair-first chunks | Before provider research, safe Plex repairs (canonical, local album grouping, Artist-only) run as chunks in write order: whole albums (same current album title) packed up to 8 tracks, never split, at most 3 chunks at a time. A track waits only for its own chunk before it is decided, so it is never written while its own repair runs, the first decision does not wait for the whole repair lane, and a track outside every repair never waits. A trusted-local track whose repair is still running is not sent to provider research yet | `plex_sync_mode` = automatic |
| Background path-stable waves | A track whose path did not change needs no scan, so it is synchronized in a background wave of at least 12 finished tracks while later tracks are written. One wave runs at a time; each track goes to exactly one wave, in write order. Tracks not yet in a wave when the last track is written go to the final `path_stable` lane, which runs beside the renamed lane. A wave track whose file changed later (for example an item undone while the batch was paused) is synchronized again at the end | `plex_sync_mode` = automatic; wave size `BEATNEAT_FULL_AUTO_PLEX_WAVE_TRACKS` (default 12, 0 = off) |
| Renamed tracks stay after the last write | A renamed track has to be found by a folder scan. Scanning while later tracks are still written would scan folders more than once and see unfinished folders, so renamed tracks keep one scan per folder after the batch's last write | — |
| Renamed-track regrouping | In folders with mixed files, Plex's scanner can file a renamed track into another album of the folder (with a blank artist under another album artist and album, for example), even after it verified. After the renamed lane, Full Auto waits for Plex's scan to settle (at most 120 s), compares every renamed track and every path-stable track in a re-scanned folder (all of them after a full-library fallback scan) with its tags, and runs the Plex Sync repair (update and lock, album identity, artist, album consolidation, verification) for each track that differs in an authorized Title, Artist, Album Artist, Album or Date. The repair is the `renamed_regroup` lane and counts in `plex_sync`. The delayed re-check after the poster delay (45 s, at most two rounds) resolves every renamed track (at most 1,000) again by its physical path instead of the cached Plex item, because Plex can re-add renamed files as new items under unrelated artists and albums while the cached item still verifies. A renamed track that differs, or that Plex no longer resolves, is re-synchronized (`renamed_resynchronized_count`) | `plex_sync_mode` = automatic |
| Delayed metadata re-check | Late Plex rescans can re-file a track again. After the poster re-check delay the same tracks are compared once more and repaired; a round that repaired something is followed by at most one more delayed round. The metadata round runs before the poster re-check. The poster re-check covers only written covers whose Plex poster the batch changed (or that still differ or were not verified), and with nothing to re-check the delay is skipped. A [second poster check](artwork-and-covers.md#compilation-sleeves-0770) follows one settle delay later | delay `BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS` (45 s); `plex_second_poster_recheck` |
| Kept compilations are never fully synchronized | A track that kept its release (release-preserved) publishes only Title and Artist, plus an Album or Date that Plex left blank. If Plex filed it into another album, the track is reported under `withheld_paths` and stays for review: a full sync can make such a track a one-track album (Plex files a track by its track artist when the album-artist edit names it) | `full_auto_moderate_evidence`, Review locks |
| Post-apply waits follow the work | A scan wait for tracks Plex has not indexed ends as soon as all of them are indexed, and the immediate regroup settle ends as soon as nothing needs a repair (probed every 6 s); this holds for any number of tracks, because each probe checks the next 64 still-pending tracks. Every Plex wait of a batch shares one watch per scan: a scan is waited for at most five minutes in total, and once a wait's tracks were indexed during it, the Artist-refresh waits end too instead of each waiting for the same flag. The delayed re-check still waits for the scan to settle (≤ 120 s). `timing.plex_delayed_recheck_seconds`, `timing.plex_scan_wait_seconds` and `timing.plex_settle_wait_seconds` show where the time went | `plex_sync_mode` = automatic |
| One cover for each album | Plex has one cover for an album. When its files carry several, the album's cover is the one that its own cover file (`cover.jpg`, `folder.jpg`) shows, else the one that most files carry, else the one that Plex shows, else the first file's. Every comparison uses this rule, also one of a part of the album: it reads the covers of the album's other files too. A file with another cover is named (`other_album_cover`) and never sent, so a second comparison finds nothing | — |
| Artists that Plex names itself | While Plex shows every song of an artist under a name of its own, a sync can't change that name: Plex finds the same artist again. The preview lists these artists (`plex_artist_changes`); Sync to Plex leaves them to Plex artist items. This holds only when Plex has read the files since they were written, all songs of the artist say the same other name, and Plex has no artist of that name. All other album artists are ordinary changes | — |
| Nothing is waited for twice | A sync looks at an accepted change for one series of looks (0.5, 1, 2 and 4 s), sends it once more, and looks for one more series. What Plex doesn't show then is reported, and no later step of the sync waits for it again | — |
| An album that a confirmed sync took apart | Plex makes a new album for every song whose album artist or album changes. A confirmed sync merges these pieces again. It proves them by keys, never by time: the piece is in no list of albums read before the first request, and it holds only songs that this sync moved, all from the same album. An album that was there before is never taken apart. It takes the pieces in only when the preview named it for each of their songs (`album_joins`), it has the same key and the same songs as in the comparison, and Plex has no other album of that artist and name. A song joins only what its own row named: one that Plex listed after the comparison gets its values, but joins nothing. All of this is checked again right before the request. What can't be proved stays. The result counts once, after the last request, from what Plex answers: for each album before the sync and each name that its songs got, the albums that hold these songs now. More than one is a split album (`album_splits`), whoever was allowed to join what. A song in one piece beside the album that it belongs to is in `songs_apart`, also when Plex gave its old album the new name instead of making one. In the window, the result of an update that was stopped and continued counts every song that was confirmed, not only those of the last run. A large update compares a named album whole in the part that joins it: changes of that album's own songs go out with their own part. A comparison offers to merge only songs of one date, so the result says when their dates differ or are missing (`needs_one_date`) | `plex_merge_sync_album_splits` |
| No cover on a misfiled album | A direct update that moves a track to another album does not upload the cover to the album it was compared in (that album's poster belongs to its other tracks); the cover waits until the person compares and confirms the new album. The poster re-check skips a track that sits in another album (`regroup_pending_paths`) | — |
| Counting | A renamed or newly found track's differences when Plex first finds it count as its starting state, so repairing it counts in `tracks_repaired_count`, `album_identity_repaired_count` and `field_repaired_counts`. Counters are distinct tracks; a re-verification lane does not add to `track_count` | — |

A tranche's Plex step and the re-sync also run the [regroup](#plex-regroup-0796) after every write.

<a id="plex-check-and-planned-batches-0782"></a>

## The Plex check

`plex.check` verifies written files in Plex inside the tool. It finds each file by its exact path
(never by a title search), so a rename's new Plex item is found and reported re-keyed, and a former
path of a selection is followed to the file it became. It compares the file's tags and cover with
Plex's track, album container and poster.

| Status | Rule | Setting |
|---|---|---|
| `synchronized` | Title, artist, album artist, album, date and poster agree; differences the settings accept (a credited name, below) are listed in `accepted_differences` | `plex_check_artwork` |
| `different` | One of them differs (`different_fields`); the album container's title, artist and year are reported apart (`album_differences`) | — |
| `not_in_plex` | No Plex item holds the exact path; a file held only as another item's extra part is found by a folder query | — |
| `misfiled` | Plex's artist names neither the file's artist nor its album artist (spellings of one act are related: identity, containment, similarity); Various Artists only for a Various Artists album artist, and a Various Artists original by decision is correct there | `plex_check_misfile_similarity`, `plex_check_va_originals_correct` |
| `album_split` | One folder's album (album tag and the album artist `plex.sync` files it under) is in two or more Plex containers | `plex_check_album_siblings` |
| `va_split` | A [Various Artists album](#various-artists-0789)'s track under another artist; a default re-sync status | `plex_various_artists_tag_authority` |
| `va_needs_research` | A track whose Various Artists tags nobody decided: not misfiled and not re-synchronized (`va_needs_research_count`) | `plex_various_artists_split_repair_scope` |
| `not_in_inventory` | The path is no Library file, nor a former path of one | `plex_check_follow_renames` |

- **Multi-part items.** A multi-part item is read part by part: a part whose file is gone is the
  name before a rename (`stale_parts`; Plex drops it when its trash is emptied); another existing
  file in the same item means Plex merged two files (`shared_with`; split the item in Plex).
- **Splits and frames.** For a split, `plex.check` reports each container's guid and year, the
  files' original-date frames, and the `plex.album_duplicates.consolidate.preview` call for a
  same-folder split.
- **Tags Plex ignored.** Tracks Plex filed with no track artist and no date, or under an unrelated
  artist in another act's album, are listed under `ignored_tags` (`no_track_artist_or_date`,
  `unrelated_container`); the [regroup](#plex-regroup-0796) moves them.
- **Posters.** A lost, unfetchable or much smaller poster is a difference; see [Album posters in
  Plex](#album-posters-in-plex).
- **The re-sync.** `plex.check.resync.*` runs the existing `plex.sync` over the differing files in
  batches of whole folders (`plex_check_resync_batch_size`, 256) with a pause between them
  (`plex_check_resync_pause_seconds`, 30 s), then checks them again; nothing is written to media.
  Files the check left out of `resync_paths` (credited names, joint credits whose ids name one
  member) are left out of `plex.check.resync.preview` too (`left_out`).
- **The misfile audit.** `plex.misfiled.audit` applies the same rule to named artists, the artists
  Plex added since a time, or the whole library. Under Plex's Various Artists a track with an empty
  album artist and the compilation flag set is correctly filed (`various_artists_tags`), and the
  audit reads the compilation flags of every file without an album artist
  ([`plex_various_artists_tag_authority`](settings/plex.md#setting-plex-various-artists-tag-authority) = `enforce`).
- **Verified tracks Plex still files under Various Artists.** `plex.misfiled.list` lists tracks
  whose current tags research confirmed, whose Album Artist tag names a real artist on a named album
  and whose file has no compilation flag (ID3 TCMP, MP4 cpil), when Plex's album artist for them is
  Various Artists. It only reads; its `paths` are the input of a normal Plex Sync. Tracks tagged
  "Various Artists", flagged as compilations or kept as a soundtrack or compilation original are
  never listed: a full sync of a kept compilation makes a one-track album.
- **A folder whose tracks Plex never adds back.** `plex.check.folder` diagnoses it: the files and
  their tags, names Plex may read differently on the NAS, attributes, `.plexignore`, the library's
  folders, Plex's items around the folder and the items holding its files as parts or under old
  names, then what to try (a targeted scan of the exact folder, a forced refresh, the scanner log, a
  rename round trip).

**Joint credits and credited names in the check.** An album artist that joins two or more acts can
carry MusicBrainz ids of only one of them, and then Plex files the album under that one act after
every re-sync. The check diagnoses this instead of re-syncing it; how joint credits and credited
names are recognized, and the id rewrite, are described with [the joint-credit
rules](credits.md#joint-credits-and-their-musicbrainz-ids).

| Diagnosis | Rule | Setting |
|---|---|---|
| `id_diagnosis` `id_names_one_member` | The album artist joins two or more acts, the stored ids cover fewer, and Plex's artist is one of them. The file is left out of `resync_paths`; `diagnose_and_offer` (default) also offers `library.joint_credit_ids.preview` (its `joint_credit_ids` names the rewrite's preview; nothing is written without its confirmation), `diagnose_only` diagnoses and leaves the files out without the offer, `off` makes no diagnosis and the rewrite operations refuse | [`plex_check_joint_credit_ids`](settings/plex.md#setting-plex-check-joint-credit-ids) |
| `credited_name` | The stored id's own credit on the file's release, release group or recording names the album artist as one artist's credited name (example: the release "Eric Burdon Declares 'War'" is credited to the one artist War under the credited name "Eric Burdon & War", so the file's id is right and Plex shows the entity's own name). `accept` (default) makes the album-artist difference an accepted one (`accepted_differences`; `synchronized` when nothing else differs); `report` keeps it `different` with `id_diagnosis` `credited_name`. Either way the file is left out of `resync_paths`, because a re-sync would re-parent the album under the credited name until Plex matched it by the id again | [`plex_check_credited_names`](settings/plex.md#setting-plex-check-credited-names) |

<a id="findings-0801"></a>

## Album posters in Plex

Plex takes an album's poster from its files' embedded covers, but it can lose a poster, keep a much
smaller one, or refuse an upload that is too large. The check treats a lost or much smaller poster
as a difference, every upload sends a copy Plex accepts, and a library-wide audit finds and repairs
broken posters from the files' own covers.

```mermaid
flowchart LR
    A["plex.posters.audit<br/>(read-only)"] --> S{"Poster"}
    S -->|ok| OK["Nothing to do"]
    S -->|"missing / none"| C{"Files' embedded covers"}
    S -->|unreadable| UR["Reported"]
    C -->|"one cover wins"| R["repairable"]
    C -->|"they disagree"| D["covers_disagree:<br/>a reviewer chooses"]
    C -->|"none, tags fit"| N["no_embedded_cover"]
    C -->|"none, folder or<br/>placeholder tags"| M["misidentified:<br/>library.deep_research"]
    R --> P["repair.preview: cover,<br/>SHA-256, size, votes"]
    P --> X["repair.execute: upload,<br/>fetch back, journal"]
    X --> U["repair.undo: Plex's<br/>former poster"]
```

| Rule | Behavior | Setting |
|---|---|---|
| A lost poster is a difference | Under `poster_missing` (default), a poster whose reference (`/library/metadata/<k>/thumb/<ts>`) answers HTTP 404 or 410 or no bytes, or that Plex does not list while the file embeds a cover, is `poster_missing` (the item's `poster_finding`: `missing` or `none`), a difference: `plex.sync` and `plex.check.resync` upload the file's own cover, and the poster step fetches the poster back after the write. Any other failure (Plex did not answer, the image does not decode) says nothing and stays `presence_only`. `presence_only` as the setting's value checks only that a poster is present (`artwork_content_status` `presence_only`) and calls such albums synchronized | [`plex_check_unfetchable_poster`](settings/plex.md#setting-plex-check-unfetchable-poster) |
| A much smaller poster is not the cover | Under `smaller_is_different` (default), a poster less than half the size (longer side) of the cover the file embeds, the cover's size capped at `plex_poster_upload_max_pixels`, is `different_image` (`poster_finding` `smaller`), and the poster step uploads the cover again. Example: after a cover-only write Plex re-creates the album under a new rating key with a 300 px poster instead of the reviewed 3000 px cover. `ignore` compares only the picture | [`plex_check_poster_size`](settings/plex.md#setting-plex-check-poster-size) |
| Covers over Plex's upload limit go up as a copy | Plex takes at most 10 MB per upload (an 11 MB 2842 px PNG is refused). A cover over the limit is sent as a re-encoded JPEG copy at most `plex_poster_upload_max_pixels` (3000) pixels on its longer side at `plex_poster_upload_jpeg_quality` (90), smaller copies only when that is still too big, by `plex.sync`, the re-sync, the folder-art repair and `plex.posters.repair`. The file's own cover is never touched | [`plex_poster_upload_max_pixels`](settings/plex.md#setting-plex-poster-upload-max-pixels), [`plex_poster_upload_jpeg_quality`](settings/plex.md#setting-plex-poster-upload-jpeg-quality) |
| The poster audit | `plex.posters.audit` (read-only) fetches every album's poster, `plex_poster_audit_workers` (4) at once, in rating-key order (a page from `offset`, or streamed to a report): `ok`, `missing`, `none` or `unreadable` | [`plex_poster_audit_workers`](settings/plex.md#setting-plex-poster-audit-workers) |
| Classifying a broken poster | A `missing` or `none` album is classified by its files' embedded covers: `repairable` (under `strict_majority`, default, the cover more than half of its covered tracks embed; under `plurality` the one most of them embed), `covers_disagree` (for a reviewer), `no_embedded_cover` or `misidentified` | [`plex_poster_repair_cover_choice`](settings/plex.md#setting-plex-poster-repair-cover-choice) |
| Misidentified albums | Albums with a broken poster and no embedded cover often carry wrong or placeholder tags ("[Unknown Album]" by an unrelated artist in another act's folder, or the title "title"). Under `folder_and_placeholders` (default) such an album is `misidentified` when its folder's artist is not an artist its tags name or its tags are placeholders; `placeholders_only` uses placeholders only; `off` makes every one `no_embedded_cover`. `plex.posters.misidentified.audit` lists them with each file's tags and `library.deep_research` on their paths as the next step: they are researched, never "repaired" | [`plex_poster_misidentified_check`](settings/plex.md#setting-plex-poster-misidentified-check) |
| The repair | `plex.posters.repair.preview` lists each album's chosen cover (source file, SHA-256, size, votes) before the execute: every cover is reviewed before it is uploaded, and only the files' own covers are uploaded, never a provider image. The execute resolves the album's current rating key, uploads, fetches the poster back (`plex_check_poster_size` applies) and journals each album | — |
| Undo | `plex.posters.repair.undo` selects Plex's former poster where Plex still lists it | — |

A folder image Plex shows for several albums is `folder_art_override`; see [Folder artwork in
mixed-album folders](artwork-and-covers.md#folder-artwork-0743).

<a id="artist-names"></a>

## Artist names: one exact spelling per artist

Plex compares album-artist strings exactly, so one act spelled two ways is two Plex artists. The
artist-name authority picks one canonical spelling per act, writes it into the files on request, and
merges the emptied Plex artists.

```mermaid
flowchart LR
    L["Library spellings<br/>(artist, album artist)"] --> I["Identity: spelling key<br/>(look-alikes, case, dashes,<br/>The, &/and, spacing)"]
    P["Plex artists + agent guids"] --> I
    M["MusicBrainz: research,<br/>alias graph"] --> I
    I --> C{"Canonical spelling"}
    C -->|1| O["Your override"]
    C -->|2| X["Plex matched title<br/>(look-alikes repaired)"]
    C -->|3| B["MusicBrainz name"]
    C -->|4| J["Most files (clean)"]
    I --> V["Variants: auto, featured,<br/>review, needs decision,<br/>keep separate"]
    V --> U["Unify: artist tags only,<br/>template rename, Plex sync,<br/>merge emptied Plex artists"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Why one artist shows several times | Plex compares album-artist strings exactly: "AC/DC" and "AC⁄DC" (a U+2044 look-alike an older tagger wrote for "/") are two Plex artists, and every "X feat. Y" album artist is one more. Research and Full Auto compare artist names folded, so without the authority a file's variant spelling would survive every write | — |
| Identity | The `artist_spelling_key`: look-alike stand-ins read as real characters; typographic and ASCII dashes, quotes and apostrophes are one; no case; a leading "The" or a trailing ", The" dropped; "&", "+" and "and" one; spaces, dots and hyphens (initials) ignored. Every letter with its diacritics and every digit must agree. MusicBrainz evidence (the artist research gave the files; the local alias graph) and Plex agent guids refine it | — |
| Canonical spelling | Your override; else Plex's agent-matched title with its look-alikes written as the real characters (even when MusicBrainz styles the name differently: "blink‐182" here); else MusicBrainz's name; else the spelling most files use. A look-alike stand-in is never canonical. The seed override is Bachman–Turner Overdrive with an en dash | `artist_name_canonical_source` (`plex` or `musicbrainz` first) |
| Your own alphabet (0.9.8) | Off by default. On, an artist written in an alphabet you do not read takes its MusicBrainz main name in your language ("Тихий Лис" becomes "Tikhiy Lis"), after your override and the band's preferred spellings and before Plex's title; every spelling of the artist converts at once. No such name: the name stays, listed with its MusicBrainz page. A name two artists carry, or a name in your alphabet another artist in the library may use (research, Plex's agent match, or a song nothing proves is this artist; checked again on every read), is never converted; the page lists the songs that keep it. Approvals write the new name only for the candidate's own MusicBrainz artist; Full Auto only in songs it writes anyway, the album artist with the artist. Turned off, only the songs a conversion wrote that still carry the new name are offered the original back. Plex showing its own name for the matched artist is the same artist, not a mismatch. The original stays in History, Undo and the artist IDs | [`artist_names_alphabet`](settings/names.md#setting-artist-names-alphabet), `artist_names_alphabet_languages`, `artist_names_alphabet_scripts` |
| Auto | Spellings of one identity that differ only in look-alikes, typography, case, "The", "&"/"and" or spacing: written as the canonical spelling without research | — |
| Featured | "X feat. Y", "X ft. Y", "X featuring Y", "X (feat. Y)", "X with Y": the album artist becomes X; the track artist follows the featured-artist setting | `featured_artist_policy`, `featured_artist_join_style` |
| Review | Aliases and typos MusicBrainz proves (BTO, a sort-name form, a former name), diacritics-only differences, and "X & His Orchestra" credits nothing proves to be X. Never automatic; unified only when named, with the review class | — |
| Needs decision | Two Plex agent matches share the identity, or no Plex match and MusicBrainz names the act differently beyond styling. Choose the spelling (an override) | — |
| Keep separate | Research links the spelling to another MusicBrainz artist (The Spinners, US and UK), or Plex or MusicBrainz knows a featured or band credit as an artist of its own (Bob Wills & His Texas Playboys). Distinct MusicBrainz artists and distinct Plex agent guids are never merged. Duets keep their own identity | — |
| Unify | 1-256 files per confirmed batch (by file, or the files of chosen identities). Only the artist and album-artist tags change (ID3 TPE1/TPE2, MP4 ©ART/aART, Vorbis ARTIST/ALBUMARTIST, APE Artist/Album Artist, ASF Author/WM/AlbumArtist), through the metadata transaction (journal, verified backup, verification, Undo); the filename template applies as in every write; the canonical spellings are recorded; Plex is synchronized (every Plex field of the written files, below); emptied duplicate Plex artists are merged into the canonical one when all their tracks carry the canonical spelling | `naming_template`, `path_update_mode`, `backup_strategy`, `artist_unify_plex_sync_all_fields` |
| The unification's Plex sync | With `artist_unify_plex_sync_all_fields` on, the unification's own sync sets every field Plex sync knows (title, artist, album artist, album, date, artwork) from each file it wrote, because Plex re-adds the renamed files as new items and re-groups album containers (the albums lose their date and keep stale artwork). Off: artist, album artist and album only. The files themselves are the same either way; the setting is part of the preview's confirmation (`plex_sync_fields`). Its waits follow [Scans and waits](#batch-plex-lookups-0759) | `artist_unify_plex_sync_all_fields` |
| Where the time went | The unification's result and its journal's `COMPLETED` event carry `timing` (plan, write, record, Plex sync, exact credits, artist merges, album splits, total, in seconds); its `plex_sync` carries the sync's `stage_seconds`, `scan_wait_*` (including `scan_wait_extended_count`), `lookup_telemetry` (comparisons, cached-identity and new-item hits, new-item pages, exact-path lookups), `elapsed_seconds` and `preview_seconds` | — |
| Convergence | Approvals and Full Auto write a recorded canonical spelling instead of a variant of it (an unlocked artist; the album artist unless the artist or album is locked); Full Auto does not keep a variant because research only restyles it. A locked artist stays | — |
| Approved credit spelling | An approved artist or album-artist credit is written in the Library's spelling of the act: the recorded one, else the most common (album artists first), else without a quoted nickname, with the diacritics a provider dropped, or by a MusicBrainz alias the Library knows. Without it, a candidate's credit would split a Plex artist (Missy "Misdemeanor" Elliott, Bruce Hornsby and the Range, Louis Jordan and His Tympany Five). `as_researched` writes the researched spelling | [`approved_credit_spelling`](settings/names.md#setting-approved-credit-spelling) (`library`) |
| Plex artist merges | A duplicate Plex artist (a local item of the identity, or its featured-credit item; never a distinct agent match) merges into the canonical one when every track Plex lists under it is a file with the canonical album artist. Its albums are the library catalog's albums of it (Plex's own artist listing leaves out compilations, and would make an artist whose albums are all compilations look empty), journaled with it; one without tracks or albums is an empty shell and merges too. One whose tracks point at an album the library does not list under it is not merged (`albums_not_in_catalog`): Plex changed it while it was read, and the next unification of the identity reads it again | — |
| Undo | Restores every file of a unification from its backups and forgets the spellings it recorded; a Plex artist merge has no automatic Undo (Split Apart in Plex Web; the journal keeps what it needs) | — |
| Order | Unify artist names before consolidating duplicate albums: once the album artists agree, Plex files the albums under one artist and the duplicate-album audit groups them | — |
| Unwritable files | The preview never binds a file its writer would refuse: a damaged source (its stored audit), or a file whose bytes are not the codec its extension names or whose container is damaged where the writer needs it (checked read-only). It is listed as not unified with the reason. See [Write readiness and failure isolation](safety-gates.md#write-readiness-0748) | — |
| A file fails while written | The batch is restored from its backups, the failing file is left out and the rest are written again (at most three more times); the result is *partial* or *failed* and names every failed and unwritten file. Plex sync, playlist carry, artist merges and Undo cover only the files written | — |

## Spelling splits in Plex

Plex can file written tracks under albums and artists that differ only in spelling ("Sérgio
Mendes" and "Sergio Mendes", "Thirty Eight Special" and "38 Special").
`library.spelling_splits.audit` lists them (`spelling`, `name_form`; `credit_differs` is reported
only), and its confirmed rewrite writes Plex's spelling. A tranche's plex step runs this audit over
what the job wrote.

## Which spelling the spelling-splits audit proposes

Plex can split one album or artist into two when copies spell it differently. The spelling-splits
audit proposes one spelling per album
([`spelling_splits_authority`](settings/names.md#setting-spelling-splits-authority)):

- the release's own title first: a file already in it is kept (`release_title_kept`);
- at most one spelling per album;
- artists by the artist-name authority's order, else Plex's spelling;
- each field names its `basis`.

Example: the audit does not propose Plex's spelling for a file that already has the release's own
(*High School Musical*'s colon form), nor two spellings for one album Plex had split (Miss E's
*…So Addictive*). A release's billing form of an act (`artist_name_release_billing`) and billing
forms of one act (a surname either way, a band billing, an initialism) are kept by the spelling
audits and synchronized by the Plex check; they are no spelling split.

<a id="plex-artist-repair-0762"></a>

## Plex artist items the tags disagree with

A Plex artist item can carry a title that is another spelling of its act, name another act
altogether, or hold several acts' tracks. `plex.artists.repair` classifies each item by what its
tracks' files say and repairs the title or re-files the tracks; media files never change.

```mermaid
flowchart LR
    P["Plex artist items<br/>+ track catalog"] --> T["Each track's file:<br/>album artist (plex.sync's rule)"]
    T --> I["Identity + canonical spelling<br/>(artist-name authority)"]
    I --> R{"How the title<br/>names it"}
    R -->|canonical / tag| OK["ok"]
    R -->|another spelling| TD["title_differs:<br/>set the title, locked"]
    R -->|another act| UN["unrelated: re-file into its item,<br/>or unmatch + set the title"]
    I -->|several acts| MX["mixed: re-file the<br/>other acts' tracks"]
    I -->|two items| DU["duplicate_items: merge<br/>(plex.artists.merge)"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| What a track says | Each Plex track's file names the album artist Plex should file it under, as `plex.sync` does: the album-artist tag, or the track artist when that tag is "Various Artists"; a song whose original release is a soundtrack or compilation keeps "Various Artists". Its identity and canonical spelling are the artist-name authority's (an override first; a recorded spelling stays; else Plex's agent name within the identity, MusicBrainz, the most files). Tracks that are not inventory files (or have no artist tags) are unknown | `artist_name_canonical_source` |
| Classes | `ok`: one identity and the title is its canonical spelling or exactly a tag's own spelling (a featured album-artist credit is the tag unification's work). `title_differs`: one identity, the title another spelling (look-alikes, case, typography, "The", "&", spacing, "Last, First", diacritics) or a featured or accompaniment credit of it. `unrelated`: one identity the title does not name. `mixed`: several identities. `duplicate_items`: two or more items titled for one identity. `unknown_tracks`: no track is an inventory file; `empty` | — |
| title_differs | The title (and the sort title, its "The X" moved to "X, The") is set to the canonical spelling and locked; the agent match is kept (the same act). When another item already holds the identity, the tracks are re-filed there instead of naming a second item after it. Not here: a MusicBrainz alias, a damaged or partial name ("Ella Mai" in "[muzmo.ru] Ella Mai"), tags written "Last, First", and a diacritics title that is the act's MusicBrainz name: the tags are what differs (the artist-name review list) | `plex_artist_repair_lock_titles` |
| unrelated | The tracks are re-filed into the item named for their act when there is one; otherwise the online agent match (it names another act) is removed and the item is named after the tracks' act, locked | `plex_artist_repair_unmatch_contradicting`, `plex_artist_repair_refile_tracks` |
| mixed | The home is the identity the title names most strongly. The tracks of the identities the title does not name are re-filed by their tags (album artist and album, Plex's reparenting fields as `plex.sync` sends them); tracks of an alias, a partial name or another credit of the title's act stay; then, when the title is another spelling of the home, it is set to the canonical spelling. No home: nothing is done | `plex_artist_repair_refile_tracks`, `plex_artist_repair_joint_credits` |
| Joint credits | A track credited to a joint credit that shares an act with the title ("Lil Peep & XXXTENTACION" under "Lil Peep", "Neil Young & Crazy Horse" under "Neil Young") stays: Plex files a collaboration under one of its acts. `refile` moves it like any other act | `plex_artist_repair_joint_credits` |
| Never | Various Artists (or Unknown Artist, "(Multiple Artists)") is never renamed or unmatched; tracks Plex files in the Various Artists container against their tags are the misfiled-track lane's (`plex.misfiled.list`, `plex.sync`). A stray item so named that holds no Various Artists track at all (a local one-track item next to the real one) has its tracks re-filed by their tags. A title locked in Plex Web is never overwritten (a lock this repair set is its own). An item with tracks that are not inventory files is not renamed or unmatched. Duplicate items are never merged here. Media files never change | — |
| Confirmation and verification | The preview binds each item's title, sort title, guid, locks and exact track rating keys, the steps and the settings; any change refuses. Each item is journaled before its first Plex request; an unmatch Plex does not show stops the item before its title changes; every step is verified by reading Plex again (title, lock, sort title, guid, the item's tracks, where each re-filed track landed) | — |
| Undo | One repair or a batch: the previous title, sort title and locks, and the removed agent match (Fix Match to the guid Plex reported). Refused when the title changed since. Re-filed tracks stay where their tags file them; the journal keeps where they were | — |
| Plex may file a track back | Plex's agent groups some acts by its album matches (an alias, a band and its leader); a re-filed track Plex files back is reported (`refiled_tracks_still_here`, outcome `unverified`) and not retried | — |
| Sort title | Plex omits `titleSort` when the stored sort title equals the title, so the absent sort title of an item read for a preview is its current title, and a retitle sets the sort title too unless the title's sort form is already it; otherwise a retitled item would keep sorting under its old name ("Benny Goodman" sorting as "Arthur Clough/Brunswick Qt."). A sort title equal to the title reads back absent: it is verified by the title and the sort title's lock being as sent; any other absent or different sort title is not. Undo puts the previous title back as the sort title when Plex showed none before. An item an earlier repair of this tool retitled while Plex showed no sort title, and that still sorts as its previous title, is repairable again (class `ok`, one `retitle` step setting the sort title) | `plex_artist_repair_lock_titles` |

Examples: the only Jay-Z item, titled "JAŸ-Z", is `title_differs` and is set to "Jay‐Z" and locked
(its one "JAY‐Z & Linkin Park" track stays, a joint credit); an item an agent matched as "Dan O'Day"
whose tracks are Alan O'Day's becomes a second "Alan O’Day" item, a duplicate to merge.

<a id="plex-artist-merge-0763"></a>

## Merging duplicate artist items

`plex.artists.merge.preview` / `.execute` (Tools > Plex artist items, More > Merge duplicate items) merge the items
titled for one artist (`title_homes`: look-alikes, case, typography, "The", "&", spacing, "Last,
First") into one, through Plex's merge, the call the artist-name unification sends for the
identities it writes.

| Rule | Behavior | Governed by |
|---|---|---|
| Refused as a whole | The artist-name authority has no canonical spelling (`identity_needs_decision`: almost always two items matched to two different online artists), unless the only agent-matched item names it (below) or the spelling rule for two or more agent matches chooses one (below); the canonical spelling holds a look-alike, Various Artists, or an item's title resolves to another identity (`titles_name_other_artists`: an override or the alias evidence keeps the names apart) | `plex_artist_merge_agent_match_canonical`, `plex_artist_merge_multi_match_spelling` |
| The primary | The item the others merge into keeps its rating key, agent match, poster and biography: an agent-matched item before a local one, the canonical title before another spelling, the identity's own agent match before another, then the lowest rating key. Its title, when another spelling, is then set to the canonical spelling (locked, as a repair's retitle, with its sort title) | `plex_artist_repair_lock_titles` |
| A duplicate merges | Not matched to another online artist than the primary (`distinct_agent_match`: for Plex two acts; not raised for the agent matches the two-or-more-matches rule chose a spelling for); only tracks of the identity (`holds_other_artists`: re-file them first with `plex.artists.repair`); only inventory files (`unknown_tracks_present`); every track tagged with the canonical spelling (`tags_still_differ`: Plex groups tracks by that tag; the unification writes the tags and merges) | `plex_artist_merge_require_canonical_tags` |
| Confirmation and verification | The preview reads every item of the artist again (title, sort title, guid, locks, complete track membership, the files' tags) and binds them, the plan and the settings; any change refuses. An artist for which Plex added an item since the audit is refused (`new_item`). Each artist is read once more just before its merge, and one that changed meanwhile is left out. Each artist is journaled (`kind` `merge`) before its Plex request; the merge is verified as the unification's: the duplicates are gone, the primary keeps its guid and holds every track with its rating key. Only then is the title set and verified | — |
| No Undo | Plex restores no merged item (Split Apart in Plex Web creates new items), so a merge is not undone by the tool; `plex.artists.repair.undo` names it `not_undoable`. The journal keeps every merged item's rating key, title, sort title, guid, locks and track rating keys for a manual reversal | — |

<a id="plex-artist-merge-agent-0765"></a>

**The agent-matched item's title.** A local "5th Dimension" item beside the agent-matched "The 5th
Dimension" leaves the authority without a canonical spelling. By default the Plex name is the
canonical spelling (`artist_name_canonical_source` = `plex`), so with
[`plex_artist_merge_agent_match_canonical`](settings/plex.md#setting-plex-artist-merge-agent-match-canonical)
(default on) the matched item's title (look-alikes repaired) is the canonical spelling when:

- the authority has no canonical spelling;
- exactly one item of the group is agent-matched (a `plex://` or `mbid://` guid);
- that item holds tracks of the artist;
- every other item's known tracks are the artist's.

The plan notes it, and every plan, preview group, refusal, result and journal entry reports
`canonical_source: agent_matched_item` (else the authority's own source: `plex`, `musicbrainz`,
`majority`, `user_override`).

Never for two agent matches (two online artists for Plex), an item holding another artist's tracks,
research that links the spellings to two MusicBrainz artists (`keep_separate`) or Various Artists.
The duplicate rules still apply: with `plex_artist_merge_require_canonical_tags` a duplicate whose
tracks are tagged with the other spelling is refused (`tags_still_differ`), and the artist-name
unification writes no tags for an identity without a decided spelling, so such a group merges only
with that setting off or an override. Merges stay previewed, journaled and verified.

<a id="plex-artist-merge-multi-0768"></a>

**Two or more agent-matched spellings.** Plex can match two or more items of one artist under
different spellings ("5th Dimension" and "The 5th Dimension").
[`plex_artist_merge_multi_match_spelling`](settings/plex.md#setting-plex-artist-merge-multi-match-spelling)
(Settings > Plex and media servers > Artists and agent matches > Merge spelling, several matches) chooses the spelling; by default it is
the MusicBrainz spelling:

<details><summary>The three spelling choices and what each leaves for review</summary>

| Choice | The spelling kept | `canonical_source` | Left for review (`identity_needs_decision`, `spelling_review`) |
|---|---|---|---|
| `musicbrainz` (default, "MusicBrainz spelling (default)") | The agent-matched item whose title matches the artist's MusicBrainz name as the tool already stores it for these tracks (the artist-name authority's MusicBrainz alternative: research of the files' recordings; never a live MusicBrainz call in a preview). Compared look-alike-aware (`folded_spelling`: look-alikes repaired, typography and case folded; "The" still counts). Several agreeing spellings: the one equal to the MusicBrainz name | `musicbrainz_name` | `no_musicbrainz_name` (none stored), `musicbrainz_agrees_with_none`, `musicbrainz_ambiguous` (several agree, none exactly), `several_musicbrainz_artists` |
| `most_tracks` ("Spelling of the item with more tracks") | The Plex title of the agent-matched item holding the most of the artist's tracks | `most_tracks` | `most_tracks_tie` (items of different spellings tie), `several_musicbrainz_artists` |
| `review` ("Leave for review") | None: such groups wait for an artist-name override | — | `spelling_review_setting` |

</details>

- Both choices also leave a group for review when the tracks belong to several MusicBrainz artists
  (the research evidence of the identity, the authority's id and the tracks' alias-graph ids: the
  items may be two acts; the authority's `keep_separate` is never overridden), when the item with
  the chosen spelling holds none of the artist's tracks (`no_tracks_of_the_artist`) or when another
  item of the group holds another artist's tracks (`other_artists_tracks`: re-file them first).
- The chosen item is the primary (an agent match before a local item, then the chosen item, then the
  primary order above); the other agent-matched items the rule decided between merge into it
  (`distinct_agent_match` is not raised for them: the spelling rule treats them as one artist).
- When the primary's title is another spelling (a look-alike title, compared folded), the retitle
  and lock step sets the canonical spelling (`plex_artist_repair_lock_titles`).
- `plex_artist_merge_require_canonical_tags` keeps its meaning: a duplicate whose tracks are tagged
  with another spelling is still refused (`tags_still_differ`).
- Every plan, preview group, refusal, result and journal entry reports `canonical_source`; a group
  left for review reports `spelling_review` (code and message); the audit's merge summary counts
  `canonical_sources` and `spelling_review_reasons`; the desktop details name the spelling or the
  review. The setting is bound into the confirmation.
- `scripts/measure_plex_artists.py` (read-only) reports `merge_spelling_choices`: how many groups
  each choice would merge.

What stays unmerged with the defaults: groups whose items are matched to two different online
artists (two "Alice Cooper" items, for example) have no canonical spelling; a duplicate tagged with
another spelling, mostly look-alikes such as "B․B․ King", waits until the unification writes the
tags and merges; a duplicate that also holds other artists' tracks or tracks that are not inventory
files does not qualify.

<a id="plex-operations-addons-0797b"></a>
<a id="findings-1102-1103-0798b"></a>
<a id="findings-1104-0799"></a>

## Agent matches of same-named acts

Plex's music agent can match an artist to another act of the same name. BeatNeat compares the
match with the MusicBrainz artist ids the files carry, weighs every Fix Match candidate against the
files, and keeps the files of two same-named acts apart.

Example: two bands share a name; Plex matches the shared artist to the wrong band, and a few files
of the other band carry that band's MusicBrainz id, so a simple id check would confirm the wrong
match.

| Rule | Behavior | Setting |
|---|---|---|
| After a sync: an unrelated agent match | After a sync, the artist each synchronized track sits under in Plex is checked too. When Plex created a new artist for the tag and its online music agent matched it to an unrelated artist ("Mark-Almond" shown as "C l i m a t e", for example), the match is removed (Unmatch) and the tracks are checked again, but only when the artist is an online agent match, the tag is not Various Artists and every track Plex has under that artist is a library file with the same Album Artist. A mixed artist, a local artist identity, a Various Artists tag or a Various Artists artist is only reported for review. Names count as the same artist only when they are equal after folding case, whitespace, punctuation and its look-alikes (’, ‐, ⁄), "&"/"and", number words and a leading "The": "Dan O'Day" is not "Alan O’Day" (a similarity score would call them one), while "The B-52's" and "The B‐52’s" are one artist. A track whose Album Artist is still different after the sync is checked too when its artist is an online agent match (including MusicBrainz `mbid://` matches) | `plex_sync_mode` |
| Detection | Compares the MusicBrainz id of an artist's agent match with the MusicBrainz artist ids its files carry: at least `plex_agent_mismatch_min_files` (2) files must name the same MusicBrainz artist, none of them the agent's, before a mismatch is reported (`plex.artists.agent_mismatch.audit`) | [`plex_agent_mismatch_detection`](settings/plex.md#setting-plex-agent-mismatch-detection) (`musicbrainz_ids`; `off`), [`plex_agent_mismatch_min_files`](settings/plex.md#setting-plex-agent-mismatch-min-files) |
| Fix | `match_or_unmatch` (default) matches the Fix Match entry carrying the files' id, else unmatches; `unmatch` only unmatches; `report` reports. Journaled and undoable | [`plex_agent_mismatch_fix`](settings/plex.md#setting-plex-agent-mismatch-fix) |
| A reviewer's choice | Under `with_confirmation` (default) a reviewer's `guids` choice in `plex.artists.agent_mismatch.preview` is planned whatever the verdict (`match_confirmed`, `mixed`, `files_unknown`, `agent_ids_unknown`), because the files' own ids can be the wrong act's; the plan says `overrides_verdict`, the override is bound into the confirmation, and the journal records the verdict it overrode. `mismatch_only` applies a choice to a `mismatch` only and refuses any other verdict | [`plex_agent_match_reviewer_override`](settings/plex.md#setting-plex-agent-match-reviewer-override) |
| Identity check | Under `weigh` (default) every Fix Match candidate is weighed against the files: its name against the artist's title and folders, its MusicBrainz disambiguation and areas against the folders and tags, its active years against the years the files name. A pick of another name is refused, and a targeted audit reports `identity_doubt` with the guids preview of the better entry | [`plex_agent_match_identity_check`](settings/plex.md#setting-plex-agent-match-identity-check) |
| The files' ids | Under `offer_rewrite` (default) the files whose MusicBrainz artist id contradicts the chosen match are listed, and `plex.artists.agent_mismatch.file_ids.preview` rewrites those ids through the metadata transaction (journal, verified backup, Undo); `flag_only` lists them; `off` does neither | [`plex_agent_match_file_ids`](settings/plex.md#setting-plex-agent-match-file-ids) |
| Same-name acts keep their own ids | After a reviewer's `guids` choice, each file whose id contradicts the chosen match is weighed on its own: its own id's act against the chosen match, by their MusicBrainz profiles (disambiguation words, areas, active years) and, under `compare`, the titles of their release groups and recordings, against the file's folders, title, album, album artist, genre and date. Only files the chosen match fits better are offered the id rewrite; a file its own id fits better is `distinct_act_same_name` (its title is that act's single, its date lies in that act's years), even with evidence `identity_unknown`. `plex.artists.agent_mismatch.file_ids.preview` skips both unless a reviewer names them in `include_paths`. `rewrite_all` offers every contradicting file the rewrite | [`plex_agent_match_same_name_acts`](settings/plex.md#setting-plex-agent-match-same-name-acts) (`keep_apart`), [`plex_agent_match_catalog_titles`](settings/plex.md#setting-plex-agent-match-catalog-titles) (`compare`; `off`) |
| The split a reviewer may choose | When a minority act's files sit under one Plex artist (`distinct_act_same_name`), the agent-match plan offers a reviewer the split (`file_ids.split_offer`, never the next step): the artist's files without a MusicBrainz artist id are weighed like the contradicting ones, and those the chosen match fits better get its id through `plex.artists.agent_mismatch.file_ids.preview` with `fill_missing_ids` (metadata transaction, journal, verified backup, Undo). It is offered only when the check is not blind and the majority outnumbers the minority; the minority keeps its own id | [`plex_agent_match_split_offer`](settings/plex.md#setting-plex-agent-match-split-offer) (`offer`; `off`) |
| A blind check | When MusicBrainz does not answer, the check is blind: `identity_check: unavailable` at the top of the preview, `unknown` (never `neutral`) for every candidate, and no rewrite for files it could not judge | — |

> [!NOTE]
> Plex groups a library's artists by name, so the files of two same-named acts stay under one shared
> Plex artist even with their own ids. Plex may use the files' ids when it matches the artist again
> (after a scan, Refresh Metadata or Fix Match): expected, not guaranteed. If Plex still lists one
> artist, a distinguishing album artist stays the reviewer's choice (`split_note`).

<a id="duplicate-albums-0744"></a>

## Duplicate albums under one artist

Plex's scanner assumes one album per folder, so identical tags in two folders make two albums, and
tags that differ (album artist, title spelling, year) split albums further.
`plex.album_duplicates.audit` finds such groups read-only, and the consolidation merges a group only
when nothing says its containers are different albums.

```mermaid
flowchart LR
    A["Plex album pages (read-only)"] --> B["Group: Plex artist +<br/>title identity"]
    B --> C["Page of groups: tracks, folders,<br/>inventory tags, 3 MusicBrainz samples"]
    C --> D{"Keep-separate reason?"}
    D -->|yes| K["Keep separate<br/>(reason shown)"]
    D -->|no| P["Primary: agent match,<br/>most tracks, oldest"]
    P --> Q["Preview binds containers,<br/>track keys, primary"]
    Q --> R["Execute: re-read, journal,<br/>Plex merge, verify"]
    C --> T["Tag disagreements:<br/>the plan a tag write would follow"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Why Plex shows one album twice | Plex's scanner assumes one album per folder: identical tags in two folders make two albums (most groups have disjoint folders). Tags that differ (album artist, title spelling, year) split albums further | — |
| Group | Same Plex artist (rating key) and the same title identity: case, accents, typographic dashes, quotes, apostrophes and their look-alikes, punctuation, `&`/"and", a leading "The" and disc suffixes (`CD1`, `Disc 2`, `[Disc 1]`, `, Disc 1`) are folded. Edition words in a bracketed or dash-separated qualifier (Deluxe, Live, Mono, Stereo, Remaster, Expanded, Anniversary, Acoustic, Unplugged, Demo, Remix, Bonus, Single, EP ..., or a generic "Edition") are kept apart; other qualifiers are part of the title | — |
| Cause | The first that applies: album-artist tag spelling, title spelling, disc suffix, edition, year differs, year missing, identical tags with one agent match in other folders, identical tags without a match in other folders, no visible difference (a shared folder) | — |
| Keep separate | Plex's placeholder `[Unknown Album]`; two or more agent albums; containers whose files mostly name different album artists that are not aliases (folded identity, "X, The", the MusicBrainz alias graph); different editions without one agent match for every container; different MusicBrainz release groups between containers not covered by the group's agent match; years more than a year apart or a Various Artists title without one agent match or one release group for every container; over 256 containers; an unreadable container | — |
| Primary | The container matched to the group's agent album, then the most tracks, then the lowest numeric rating key | — |
| Tags | Album artist, album and year from the current inventory row, else from the file; MusicBrainz release and release-group ids from the first, middle and last file of each container. File reads are capped per call (`max_tag_reads`) | `max_tag_reads` argument |
| Consolidate | The preview binds every container, its folders, its exact track rating keys and the primary; execution recomputes and refuses any change, reads each group once more just before its merge and leaves out one that changed meanwhile, journals the group, sends Plex's merge, and verifies one container, the union of the tracks, and the artist and title unchanged (`VERIFIED`, `UNVERIFIED`, `FAILED`). 1-256 groups per call | — |
| Groups across folders | A group with containers in several folders: under `same_folder_parts` (default) the containers of one folder are decided and merged on their own, and the containers in other folders wait for the duplicates pass (a soundtrack's split in one folder merges, while a second copy of the album in another folder waits for the duplicate-copies decision); `whole_group` decides the whole group. Only same-folder splits are merged automatically | [`plex_album_consolidation_mixed_groups`](settings/plex.md#setting-plex-album-consolidation-mixed-groups) |
| Undo and durability | No automatic Undo (Plex's split is undocumented for albums). A merge persists across scans while the files stay the same; a new folder of the same album makes a new container. The durable fix is tag harmonization from each group's plan; the consolidation itself writes no tags | — |

<a id="album-splits-0749"></a>

## Albums a sync split

Repairing a track's Album Artist or Album moves it with Plex's reparenting edit, and Plex then
creates a new album container for the track, without a date, even when the album already exists
(eleven one-track containers of one album, for example). Plex documents no edit that moves a track
into an existing album, only merging albums, so every sync merges the splits it made itself.

```mermaid
flowchart LR
    E["Sync repairs Album Artist/Album<br/>(one reparenting edit per track)"] --> N["Plex: artist by name,<br/>a NEW album container<br/>per edit, no date"]
    N --> V["Scan settled, edits verified"]
    V --> X["Exact release cohorts<br/>(an empty Plex date does not<br/>drop a track)"]
    V --> F["Same folder + title<br/>under one Plex artist?"]
    F -->|"2+ containers"| O{"Container the sync's own?<br/>local, only its reparented tracks,<br/>new since the start"}
    O -->|"yes"| D{"Duplicate-album rules:<br/>keep separate?"}
    O -->|"no"| R["Reported, never merged"]
    D -->|"no"| M["Journal, merge into the<br/>existing album, verify"]
    D -->|"yes"| R
```

| Rule | Behavior | Governed by |
|---|---|---|
| Repair | After every sync's edits (manual, folder, Full Auto, artist-name unification and its Undo) and once Plex has settled, the sync merges (1) the albums of an exact cohort of its tracks (one artist, album artist, album and date) that hold only those tracks, and (2) the albums it created itself that share a folder and an album title under one Plex artist with another album: into the album that was there before (the one Plex matched online, then the most tracks, then the oldest). With the setting off, every split is reported (`merge_disabled`, skipped cohorts) and nothing is merged; a sync preview binds it when off | `plex_merge_sync_album_splits` (on) |
| The sync's own | An album is the sync's own only when Plex did not match it online, it holds only tracks the sync moved, it was not their album before, and it was created after the sync started (its rating key is above the library's newest album key at the start). Any other album is reported and never merged | — |
| Split before the sync | The exact cohort of (1) can also be an album that Plex had split before. A confirmed sync (Sync to Plex, the API, the terminal, MCP) merges it only when the confirmed comparison lists it (`album_split_merges`); one that Plex splits after the comparison is reported (`unconfirmed`). Activity names each merged album | `plex_merge_sync_album_splits` (on) |
| Nobody confirmed the list | Every other sync: the automatic follow-up and its nightly retry, Apply and Bulk Apply, Full Auto, watched folders, schedules, artist names, removed duplicates, the Plex check's re-sync, the Various Artists repair. It merges containers that share a folder and holds the others (`other_folders`): two albums that a tag write gives one title, too. The result (`held_split_albums`) and Activity name each held album, with the way to merge it: Tools > Plex > Duplicate albums. A folder for each disc (`CD1`, `CD2`) counts as different folders | `plex_merge_sync_album_splits` (on) |
| Whole before the sync | An album that was one container before the sync's edits comes together again, whatever its folders: the edits took it apart | `plex_merge_sync_album_splits` (on) |
| The artist's albums | The albums of the folder's title are looked up among every album the library lists under the artist, compilations and live albums included (Plex can file the album a reparenting edit creates as a compilation, and its own artist listing leaves those out). When Plex does not return the artist's albums, the folder is reported as not checked, never as a folder without a split | — |
| Keep separate | The [duplicate-album rules](#duplicate-albums-0744) decide every group first: different releases Plex matched, different album artists, editions, MusicBrainz release groups or years, Various Artists without proof and Plex's placeholder stay apart | — |
| Different album artists in one folder | Files of one album whose album-artist tags differ ("Blink" and "blink-182") are filed under two Plex artists. The sync and the unification report the folder; only the tags can change it | — |
| Journal | Every merge is journaled before the request (who merged, why, every album with its tracks) and verified; the duplicate-album journal lists it. No automatic Undo | — |
| Unification | After its sync and artist merges, the unification checks the albums of the files it wrote, merges a split that is provably its own (created after it started, holding only its files) unless *merge album splits* is off, and reports any other split | `merge_album_splits` argument |

<a id="plex-regroup-0796"></a>

## Regrouping after tag writes

After a write changes a track's album or album artist, Plex can keep each track in a one-track
container (often under "[unknown]"), file it under an unrelated artist, or mix two albums in one
container, and the re-sync's per-track edits do not merge such containers. `plex.regroup` moves the
tracks into the album their tags name and verifies the result with `plex.check`; a post-scan sweep
catches what later Plex scans misfile.

```mermaid
flowchart LR
    W["Tag write, re-sync or<br/>tranche Plex step"] --> G{"Containers the<br/>tags disagree with?"}
    G -->|"one-track containers,<br/>same folder"| M["Merge into the container<br/>the tags name (scan + refresh<br/>when it is absent)"]
    G -->|"shared container or<br/>tags Plex ignored"| T["Move each track on its own<br/>to the album its tags name"]
    M --> V["plex.check, up to 4 times<br/>after Plex's activity ends"]
    T --> V
    V --> J["Journal: VERIFIED or<br/>UNVERIFIED; plex.regroup.undo"]
    S["Any later Plex scan"] --> SW["Post-scan sweep: tracks<br/>created since the watermark"]
    SW --> R["Re-sync, then the regroup"]
```

| Rule | Behavior | Setting |
|---|---|---|
| When it runs | `plex.regroup` on request (`plex.regroup.preview` shows the plan first); the re-sync (`plex.check.resync`) and a tranche's Plex step after every write under `regroup` (default), so new writes Plex files wrongly are repaired automatically; `report` lists the disagreeing containers (`regroup` in the re-sync's verification) for `plex.regroup` by hand; `off` neither regroups nor reports | [`plex_regroup_after_write`](settings/plex.md#setting-plex-regroup-after-write) |
| Merging one-track containers | The containers are merged into the container whose title and artist the tags name, created with a targeted folder scan and track refresh when absent (`targeted_scan`, default; `report` reports with the folder round trip). Only containers within one folder are merged by default (`same_folder`; `tags_agree` merges wherever the tags agree) | [`plex_regroup_missing_album`](settings/plex.md#setting-plex-regroup-missing-album), [`plex_regroup_scope`](settings/plex.md#setting-plex-regroup-scope) |
| Shared containers | A container that also holds another album's tracks is never merged or renamed. Under `move_tracks` (default) each of the album's tracks in it is moved on its own to the album its tags name (`reasons` `["shared_container"]`, bound into the confirmation, journaled, moved back by `plex.regroup.undo`); tracks already in their album stay (`kept_in_shared_container`). The post-scan sweep's regroup does the same. `refuse` refuses such a group (`shared_container`). Example: one folder holds an album and its later expanded edition, and Plex holds them in four containers, one mixing both albums and tracks of another act | [`plex_regroup_shared_containers`](settings/plex.md#setting-plex-regroup-shared-containers) |
| Tags Plex did not take | Right after a write Plex can add tracks with no track artist and no date, a year that is not the file's, under an unrelated artist in `local://` containers titled after other acts' albums, and a refresh changes nothing. `plex.check` lists them (`ignored_tags`: `no_track_artist_or_date`, `unrelated_container`). Under `move_tracks` (default) the regroup moves each one on its own to the album its tags name (a reparenting edit of the album, album artist, date and a differing track artist; Plex creates the album when absent), merges the new containers of one album and folder, and verifies with `plex.check`. A container holding two albums is split track by track, never renamed or merged. Each move is journaled with the container and the Plex fields the track had, and `plex.regroup.undo` moves it back. `report` lists them (`ignored_tags_paths`) and moves nothing | [`plex_regroup_ignored_tags`](settings/plex.md#setting-plex-regroup-ignored-tags) |
| Settling before the verdict | A regroup waits for Plex to settle before it calls a merge unverified: `plex.check` is asked up to `plex_regroup_verify_attempts` (4) times, `plex_regroup_verify_delay_seconds` (30 s) apart after Plex's activity ended, because Plex can show a merge synchronized only minutes after it was made | [`plex_regroup_verify_attempts`](settings/plex.md#setting-plex-regroup-verify-attempts), [`plex_regroup_verify_delay_seconds`](settings/plex.md#setting-plex-regroup-verify-delay-seconds) |
| Journal and Undo | Each merge is journaled (`plex.regroup.journal`: every container's rating key, title, artist, year, guid and tracks before), verified by `plex.check` and undone by `plex.regroup.undo` (the tracks go back to containers named as before; Plex gives them new rating keys) | — |
| Files Plex has not found | The re-sync's verification and the tranche's Plex summary list the files still not in Plex after the scan (`not_in_plex_after_scan`) | — |

**The post-scan sweep.** Later Plex scans, whatever started them, can misfile tracks no tool step
checks again. Plex's log shows the mechanism: "No match for hash", then "Found existing artist by
name" for an unrelated artist, then "Creating album '&lt;another title&gt;' for artist '&lt;that artist&gt;'";
untagged files (FLAC bootlegs, for example) show it at scale.

[`plex_post_scan_sweep`](settings/plex.md#setting-plex-post-scan-sweep) decides what happens:

- `automatic` (default), while `plex_sync_mode` is automatic: the API server checks every 5
  minutes the tracks Plex created since the last sweep (a track Plex adds, or adds again, gets a new
  rating key; the watermark is the newest one checked). It repairs the misfiled and Various Artists
  ones with the re-sync (`plex.sync`'s per-track edits move a track out of a wrong container; the
  emptied album disappears), then the regroup.
- `report` checks and lists them (`plex.post_scan_sweep.preview`), and Plex is not changed.
- `off` runs no sweep, so only a tool's own Plex step checks its writes.

Tracks whose tags Plex did not take follow `plex_regroup_ignored_tags`.
`plex.post_scan_sweep.preview` / `.execute` run it on request (`after_rating_key` sweeps from an
older track).

<a id="various-artists-0789"></a>

## Various Artists albums

A compilation is one album in Plex only when its tracks are filed under "Various Artists". Every
Plex sync files a Various Artists album's tracks there when their Various Artists tags are decided,
reports the others as needing research, and the split repair fixes past splits.

Why: Plex files a track whose album-artist edit names its track artist into an album of its own
under that artist. Expecting the track artist as Plex's album artist of a file tagged "Various
Artists" therefore splits a compilation into one album per artist, all with the same name and cover,
and each of them looks synchronized to a check that judges by the same expectation. A file Plex
scanned before its album artist became Various Artists stays under its track artist for the same
reason, until it is re-synchronized.

| Rule | What happens | Settings |
|---|---|---|
| A Various Artists album's track | The album-artist tag is a Various Artists name in any language (Various Artists, VA, Various, Vários artistas, Verschiedene Interpreten ...), or there is none and the compilation flag (ID3 TCMP, MP4 cpil, Vorbis COMPILATION, WMA IsCompilation) is set. An album artist that names an act (a composer's soundtrack under the one-composer soundtrack rule, `album_choice_film_composer_soundtrack_artist`) is that act's album whatever the flag | — |
| Every Plex sync | Files it under "Various Artists" (a Plex Various Artists item in any language counts): the album-artist edit, then the folder's album containers merged (one folder's Various Artists tags prove them one album: `one_folder_various_artists_tags`) and, once empty, the containers the tracks left (`various_artists_leftover`); each merge journaled and verified. Re-sync, Full Auto, Review writes, duplicates removals, tranche jobs and the artist-name unification all sync this way. `allow_track_artist` instead expects the track artist as Plex's album artist of such a file (each track then becomes an album of its own under its track artist); only a Various Artists original by decision keeps Various Artists then | [`plex_various_artists_tag_authority`](settings/plex.md#setting-plex-various-artists-tag-authority) (`enforce`; `allow_track_artist`), `plex_merge_sync_album_splits` |
| The Plex check | A Various Artists album's track under another artist is `va_split` (a default re-sync status); `plex.misfiled.audit` lists it with reason `va_split`. Under Plex's Various Artists, a track with an empty album artist and the compilation flag is `various_artists_tags` (correctly filed) | the same |
| The library | `plex.various_artists_splits.audit` reads every Plex track once and lists the splits by folder album and album title with counts; `.repair.preview` selects all, some folders or a pilot of whole folder albums; `.repair.execute` re-synchronizes them in paced batches of whole folders, journaled per track (`STARTED`, then `REPAIRED`, `UNVERIFIED` or `FAILED`), skipping tracks no longer split | `plex_check_resync_batch_size`, `plex_check_resync_pause_seconds`, `batch_failure_policy` |

The desktop: Tools > Duplicate albums > More > Repair Various Artists splits (a pilot or all) previews, asks and then repairs.

<a id="va-scope-0790a"></a>

**Only decided Various Artists tags.** The split repair (`plex.various_artists_splits.repair`) and
every sync file only decided tags under Various Artists. Raw compilation tags (a hits collection
ripped with compilation tags, a track whose identification has not started or is unresolved) often
belong to artists and original albums that should not fall under the Various Artists grouping:

| Rule | What happens | Settings |
|---|---|---|
| A decided Various Artists album artist | BeatNeat wrote it (the applied proposal or a reviewer's own values name Various Artists), research made the song a Various Artists original, a reviewer verified the tags ("Verified correct as is"), or its album is a convention album | [`plex_various_artists_split_repair_scope`](settings/plex.md#setting-plex-various-artists-split-repair-scope) (`decided_only`; `all` files every Various Artists tag), [`plex_various_artists_convention_albums`](settings/plex.md#setting-plex-various-artists-convention-albums) (Comedy, Test Tones) |
| The split audit | Splits of decided tags are repairable; the others are reported under `needs_research` (counts `needs_research_tracks`, `_albums`, `_album_titles`, `_folders`, `_artists`, `va_tagged_undecided`; units, album titles, a `library.deep_research` next step; `needs_research` lines in the JSON Lines report) | as above |
| The repair | The preview selects only decided splits (`needs_research_track_count` beside); the execute counts a track the check now calls `va_needs_research` (`needs_research`) and never journals it; the scope and the convention albums are bound into the confirmation | as above |
| The Plex check and every sync | `va_needs_research` (not misfiled, not re-synchronized; `va_needs_research_count`, `plex.misfiled.audit` `counts.va_needs_research`); a sync expects the album artist Plex shows (a file Plex does not list yet: the track artist) and flags the comparison `various_artists_undecided`; the Plex artist repair leaves such a track unjudged (`va_undecided`) | as above |

## One Various Artists artist in Plex

Plex can end up with several Various Artists artists: the agent-matched "Various Artists",
MusicBrainz's Various Artists under a localized name from Plex's agent ("Vários artistas"), and
unmatched "Various Artists" items Plex creates when syncs set the album artist on new albums. They
belong under one Various Artists.

- **Consolidation.** `plex.artists.various.consolidate.preview` and `.execute` merge every item
  titled Various Artists in any language (Various, VA, Vários artistas, Varios artistas,
  Verschiedene Interpreten, Artistes divers, ...) or matched to MusicBrainz's Various Artists into
  one primary (the agent-matched item titled Various Artists first). The merge is journaled and
  verified: the items are gone, the agent match is kept, and every moved track is under the
  primary. A primary that held a localized name is titled Various Artists (locked).
- **Real acts stay.** An item matched by Plex's agent to another artist is a real act's and is never
  merged (`matched_to_another_artist`).
- **The sort title.** The consolidation also sets the sort title Various Artists (locked), journaled
  and verified, also when nothing is left to merge (`retitle_sort`, a title-only consolidation). A
  primary titled Various Artists but sorted under an act's name (such as "Destiny’s Child") would
  otherwise sort under that act's letter.
- **New items after a sync.** After every Plex sync whose files carry a Various Artists album
  artist (`plex.sync`, `plex.check.resync`, the writers' post-write syncs), a Various Artists item
  Plex added during the sync merges into the primary at once, the same way; the sync result reports
  `various_artists`
  ([`plex_various_artists_after_sync`](settings/plex.md#setting-plex-various-artists-after-sync), on).

<a id="playlist-carry-0745"></a>

## Playlists

A Plex playlist entry points at one Plex item, and a file with a new path is a new item: Plex's scan
deletes the old item and its entries. BeatNeat therefore captures a moving file's static playlist
entries and puts them back on its successor at the same place.

```mermaid
flowchart LR
    A["File about to move<br/>(rename, replace, remove)"] --> B["Read static playlists once;<br/>journal CAPTURED entries"]
    B --> C["File moves;<br/>RETARGETED to its successor"]
    C --> D{"Successor in Plex?"}
    D -->|"not yet"| E["Waits for the Plex sync<br/>that indexes it"]
    E --> F
    D -->|yes| F{"Playlist now"}
    F -->|"holds successor"| G["Nothing (no second copy)"]
    F -->|"entry relinked by Plex"| G
    F -->|"stale entry listed"| H["Add, move after it,<br/>remove the stale entry"]
    F -->|"entry gone"| I["Add after the nearest<br/>surviving neighbour"]
```

| Rule | Behavior | Governed by |
|---|---|---|
| Why entries disappear | A Plex playlist entry points at one item; a new path is a new item, and Plex's scan deletes the old item and its entries (Plex keeps an entry only when another item has the same agent guid, which it relinks) | — |
| Capture | Before a write renames or moves a file, a lossless conversion replaces it, or a duplicate copy is removed, the static audio playlists are read once per operation (Full Auto: at its first move) and each entry of the moving file's item is journaled with its position, entry id and neighbours. An in-place write keeps its item and captures nothing. A failed read never blocks the file operation; the result says so | `plex_playlist_carry` |
| Successor | The written or renamed file (a case-only rename too), the FLAC of a replaced original, the kept copy of a removed duplicate (named, or the retained copy the playlist-target setting chooses, below), the restored path of an Undo. A Library Delete without `successor_paths` leaves the entry open until a successor is named | `successor_paths`, `playlist_successor` arguments |
| Carry | Once Plex knows the successor's path: nothing when the playlist already holds the successor (a playlist never holds one file twice; the first entry stays) or Plex relinked the entry; otherwise add it after the nearest surviving earlier neighbour (before the nearest later one, first when it was first, appended when none survives) and remove the moved file's stale entry. Entries that moved together keep their order | — |
| Safety | Never while the moved file is still at its old path; never the moved file's own old item; one carry at a time; every change re-read and verified; smart playlists and media files never change. Journal `plex_playlist_carry_events` is append-only | — |
| A removed duplicate's entries | Go to the retained copy the setting chooses: the best retained lossless copy (the quality model's highest; the copy the removal named wins within the class; `lossless`, default), the best retained lossy copy (`lossy`), or the copy of its own class (`same_class`); without a copy of the wanted class, the copy it was removed for. At the entry's position; a playlist that holds that copy already gets no second entry | [`duplicate_copies_playlist_target`](settings/duplicates.md#setting-duplicate-copies-playlist-target), `plex_playlist_carry` |
| Past removals | `plex.playlists.duplicate_removals.audit` finds stale static playlist entries from earlier duplicate removals, each with its target and action. `.repair.preview` lists every change, `.repair.execute` journals each edit and `.repair.undo` reverses them. **Duplicates > More > Repair playlists** previews the edits and asks for confirmation. | the same |

## Plex health and Plex's database backups

BeatNeat tracks whether Plex answers and whether Plex's own scheduled database backups succeed,
and reports both with next steps; it only reads.

| Rule | Behavior | Setting |
|---|---|---|
| Outages | Every Plex request tells a tracker whether Plex answers; `system.status` (`plex_health`) and `plex.status` report a long outage after `plex_outage_alert_minutes` (30) with the next steps; `plex_health_check_minutes` (5) refreshes the state in the background (0: never) | [`plex_outage_alert_minutes`](settings/plex.md#setting-plex-outage-alert-minutes), [`plex_health_check_minutes`](settings/plex.md#setting-plex-health-check-minutes) |
| Database backups | Plex's scheduled backups can fail silently (as 0-byte `-tmp` files, for example). When `plex_database_folder` (machine-local: Plex's Databases folder as this computer reaches it) is reachable, `plex_health`'s `database_backups` reports failed, stale (older than `plex_database_backup_max_age_days`, 7) or missing backups with the next steps | [`plex_database_backup_check`](settings/plex.md#setting-plex-database-backup-check) (`when_reachable`; `off`), [`plex_database_backup_max_age_days`](settings/plex.md#setting-plex-database-backup-max-age-days), [`plex_database_folder`](settings/plex.md#setting-plex-database-folder) |
| Backups from Plex's own logs | Plex's Databases folder is often no Windows share (on a NAS, for example). Under `plex_logs` (default), when `plex_database_folder` is not set or not reachable, `database_backups` reads the backup task's runs from Plex's own log download (`GET /diagnostics/logs`, what Plex Web's Download Logs fetches; read-only) and its scheduled tasks (`GET /butler`): `ok`, `failing`, `stale`, `none` or `unknown`. Every returned log line is redacted (tokens), the download is read at most once per `plex_database_backup_log_hours` (12), and no SSH is used. It needs `plex_database_backup_check` on; `stale` follows `plex_database_backup_max_age_days`. The log-line patterns were checked against a real server's log of a successful backup (`patterns_verified: true`); a failed copy is recognised by its non-zero result code, an error line or failure wording. With `off`, backups without a reachable folder are `not_configured` (or the folder check's `unreachable`) | [`plex_database_backup_fallback`](settings/plex.md#setting-plex-database-backup-fallback), [`plex_database_backup_log_hours`](settings/plex.md#setting-plex-database-backup-log-hours) |

A Plex outage during a duplicates run pauses the run until Plex answers (`duplicates_plex_outage`),
described with the duplicate copies' batches.

<a id="library-play-0747"></a>

## Playing a track and Plex links

[`library.play`](../automation/playback-and-track-links.md#libraryplay) plays a library file
in the built-in player or the Windows registered player. `plex.track.links` returns links
that open a track in Plex. Neither operation changes the library.

| Rule | Behavior | Governed by |
|---|---|---|
| After Rename | The track ID stays with the song. An existing path plays the file there today. A missing old path can report the verified current path. Following a rename plays only an unambiguous song and refuses a name reused by a different song. | `track_id`, `path`, `follow_renames` (default `false`) |
| What plays | A current regular supported audio file inside the saved library roots (the saved scan roots plus the Plex Windows root, the boundary writes use); relative paths, `..`, symbolic links and files reached through a linked folder are refused. A Plex rating key is resolved through the Windows-to-Plex mapping, preferring the inventory's spelling | saved roots, `plex_windows_root`, `plex_server_root` |
| Built-in player | One track at a time per process (a new track stops the current one); a preview of 1-600 s starts about one third in unless `start_seconds` is given. MP3, M4A/MP4, FLAC, Ogg Vorbis, WMA and MP2 play natively; APE is decoded by ffmpeg into a temporary WAV under the application's temporary folder (at most 15 minutes without a preview), deleted when the track ends | `ffmpeg_executable` |
| Registered player | `player=default_app` hands the validated file to the Windows registered player; the built-in player stops first | — |
| Plex links | `plex_web_url` (the LAN server's Plex Web) is the primary link, `app_plex_url` (app.plex.tv) secondary, `plexamp_url` always null; paths resolve by the exact Plex path lookup, rating keys by `GET /library/metadata`. Links never carry the token; pages use plain links, never embedded players | — |
| Safety | Nothing changes a media file, a database row or a Plex item; the playback-only MCP server never takes the writer lease and opens the database read-only | — |

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Lossless conversion and file formats](lossless-conversion-and-file-formats.md)
