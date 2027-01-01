# Duplicates

**[Automation](../automation.md)** · Previous: [Artwork and covers](artwork-and-covers.md) · Next: [Tags, names and identifiers](tags-names-and-identifiers.md)

Copies of one recording, the copy each group keeps, album-aware removal, quality profiles, the
carries of metadata, playlists and user data, the re-audit and restores.

## Groups that share a fingerprint

`duplicates.groups.list` lists the groups of tracks with the same fingerprint, for the whole
Library. It only reads.

- `total` counts the groups, `items` holds one page of them.
- `out_of_reach_count` counts the files that the last scan could not reach. They are in no group.
- `gone_count` counts the files that somebody deleted or moved.

A `total` of 0 proves that there are none only when `out_of_reach_count` is 0 and every track has a
fingerprint.

## Score-based duplicate removal

`duplicates.auto_deduplicate.preview` returns the copy to keep and every recoverable move across the
current fully loaded groups. The copy to keep is the first one of your saved duplicate ranking, with
the scan facts, saved analyses and integrity results at hand. There is no second ranking (0.9.10): a
damaged copy ranks as in Duplicates.

A move that needs a person is in the group's `refused` with its reason code and message, as in
Duplicates: `kept_copy_damaged`, `kept_copy_lossy`, `kept_copy_origin_unclear` (also a lossless copy
that has the fingerprint of a lossy one and no known origin), `kept_copy_detail_unproven`,
`kept_copy_flawed` or `kept_copy_unmeasured`.

An `.m4a`, `.wma` or `.wv` file whose codec was never measured is opened for its header. When the header
can't be read, its origin counts as unclear.

In a group of three or more copies, the plan may move a copy that is clearly worse while the page
Fingerprint look-alikes suggests nothing yet: the page is the more careful one.

`duplicates.auto_deduplicate.execute` rebuilds that plan and
requires its exact `preview_id`. Verified managed recovery is the default. The
`local_removal_destination` setting can use the Windows Recycle Bin for local files. It is bounded
to 100 groups and 256 moves and never permanently deletes
media. A copy that is another name of the kept copy's file, or of another copy's (a link, a hard
link, a folder junction, or a mapped drive and its network name: the same device and file index from
`os.stat`, no path resolved), is listed in the group's `refused` (`path`, `reason` "same file as the
kept copy (another name for it)" or "same file as another copy of its group (another name for
it)", `message`) and never moved; `duplicates.recycle.preview` refuses such a copy, and the move
itself (`DuplicateRecycleService.recycle`) checks it again just before it moves the file.

<a id="duplicate-copies-0761"></a>
## Duplicate copies of one recording

The duplicate removal preview lists exact lyrics and images in `companions` and names them
on each affected copy in `companion_paths`. The confirmation binds their identities and backup
location. Execute reports `companion_completed` and `companion_failed` by path. Restore the run
to bring back audio in managed recovery and verified companion backups. Restore audio sent to the
Windows Recycle Bin using Windows. Planned removals include the same fields for each batch.

Within one location the copy whose folder fits its own tags is kept before the reviewed
tags, the standard name and the shorter path (`duplicate_copies_prefer_fitting_folders`, default
on; [the rule](../business-logic/duplicate-copies.md#duplicate-copies-0761)). Each member of a group has `folder_fit`
(`artist_album`, `album`, `artist`, `neutral`, `scrambled_ipod_folder`, `other_album`) and
`folder_fit_label`; `decided_by` can be `folder_fit`; `kept_because` then names both folders;
the audit settings' `prefer_fitting_folders` is bound into a removal's confirmation.
`scripts/measure_duplicate_copies.py --rerank-report <report>` ranks an earlier report's removable
groups again without and with the folder fit (read-only) and counts the kept copies that change.

The copy with the best audio is kept (lossless, then higher effective bit rate, then the integrity
audit's verdict). A lossless file made from a lossy one
[counts as its source](../business-logic/duplicate-copies.md#the-detailed-duplicate-quality-model).
For tied audio, a location priority of `D:\Music\Main Library`, `*` and
`D:\Music\Device Copies` prefers the main folder, then other folders, then device copies.
For equal-length paths the last tie-break is A to Z, ignoring case. The default priority is `*`. Reviewed tags and standard names break later ties. Other copies go to
managed recovery, their playlist entries to the kept copy. Run a pilot first,
then all. ([How it works](../business-logic/duplicate-copies.md#duplicate-copies-0761).)

**`library.duplicates.audit`** takes `paths` (the look-alike groups holding any of
them, partners from the whole library) or `limit`/`offset` pages of look-alike groups (or
`report: true` for every group, streamed to `<data>/reports/duplicates-<UTC>-<id>.jsonl`, a
`header` line, one `group` line per group, a `summary` line) and `statuses` (default `copies`,
`keep_separate`; also `unproven`). Proven groups name their `pattern`.
The summary's `patterns` gives a label, rule, group count, removable group count and
potential recovery bytes for each pattern. Counts cover the same page, paths or entire report as
the summary. A member's `deciding_stage` distinguishes the exact step within its deciding factor.
`decided_against` (0.9.10) is null, or the path of a third copy that was better at that step where the
kept copy alone wasn't: its value lies within the tie band, or nobody measured it.
In a comparison (`patterns`) each group also has its whole `ranking`: `rules`, the settings that
explain it, and `rounds`, each with its `paths`, its `steps` and the copy it `kept`. A step has its
`id`, `label` and `state`, the `values` of the copies in the order of `paths`, and `out` (0.9.10):
the paths that it ruled out. The steps after it did not compare those copies.
A removal preview of one group has its `ranking` too (0.9.10), for exactly the copies it names.

Use `patterns: "compare"` to compare the whole library and save its pattern counts and group
pages. Pass `patterns: "saved"` to read that comparison across app restarts without reading
music files. `pattern` filters the groups while the summary retains the whole library's counts.
Search saved comparisons with `search` (case-insensitive title and artist word prefixes).
`subsets` combines `lossless`, `many_copies` (six or more), `plex`, and `skipped`. Give the current
review session's IDs in `skipped_groups` for that last subset. `matching` counts the filtered
groups before paging. These filter arguments apply only to `patterns: "saved"`.
In `automation call library.duplicates.audit`, HTTP and MCP, each filtered
`summary.patterns` entry adds `matching_groups` for that entry under the search and subsets.
`groups` and `removable_groups` still cover the whole comparison. `matching_skipped` counts
the supplied skipped groups under the chosen pattern and filters, before paging.
Paging uses `offset` and `limit` within that view. `stale` means the inventory, ranking
settings or relevant data changed. Removal uses its own exact preview. Pattern comparisons
cannot be combined with `paths`, `statuses` or `report`.

Another process may write while the library is compared, such as the automation server beside a
read-only window. The comparison is then still saved and returned:

- `changed_while_comparing` is true, and `stale` is true at once;
- a pattern removal asks for a comparison that is not stale;
- a removal of one group plans from the library as it is then.

Until 0.8.61 such a comparison failed after all its work ("The library changed while comparing
copies").

<a id="duplicates-compare-continue"></a>
A comparison pauses and continues from where it paused (0.8.61):

- `patterns: "compare"` keeps a checkpoint beside the saved comparison, in the cache folder. It
  pauses after `max_groups` more groups, or at the next group boundary when asked: Pause in the
  window, closing the window, or another call (below). The result then has `paused: true`; its
  page is the last complete comparison.
- `from_checkpoint` chooses how a comparison starts. `auto` (the default) continues a paused
  comparison that can continue, else begins at the first group. `continue` is refused, with the
  plain reason, when none can continue. `start_over` sets the paused one aside.
- The result's `checkpoint` says where it stands: `groups_done` of `groups_total` and `percent`,
  `paused` or `interrupted` (the app or the server stopped first), `can_continue` and, when it
  can't, `cannot_continue` with its `reason`, `continued_from` and `set_aside`.
  `checkpoint_id` says which comparison it is; each of its segments has the same one.
  `segment_id` names the segment that wrote its last line.
- A continued comparison gives the result an uninterrupted one gives. No group is compared twice
  or skipped, also after a restart of the desktop or the server.
- It can't continue when the library changed since it started (a scan, a tag write, a removal,
  a restore, new identifications), the comparison settings or the pairs kept apart changed, or
  BeatNeat was updated. An audio-quality analysis meanwhile doesn't stop it: the result is
  then marked `changed_while_comparing`, as above.
- `patterns: "checkpoint"` reads the paused comparison. With `control: "pause"` it asks the
  comparison running in another process (the automation server, a window) to pause at its next
  group boundary; `stop` is a deprecated alias of `pause`. `control: "cancel"` discards the
  paused comparison's progress, or ends the running one and discards it.
- A Cancel accepted by a comparison that stopped before it applied it (the server was stopped)
  is carried out when the comparison is next read, continued or started over.
- Removing the progress is all or nothing. While another program holds its files, Cancel is
  refused ("still in use") and both files stay. A comparison with a file missing can't continue
  (`cannot_continue: "incomplete"`); one whose accepted Cancel waits for its files can't either
  (`cancelling`).
- A read takes nothing over: a comparison whose heartbeat paused (a system sleep) keeps its
  lock until the next comparison starts. A read that carried out a waiting Cancel says so:
  `read_only: false` and `discarded: true`.
- While a comparison holds the lock, reads leave the desktop's waiting Cancels to it, or to
  the comparison that takes the lock over.
- Any error removing the files (a network share's too) refuses the Cancel and keeps both files.
  The comparison running always lets go of its lock.
- One comparison runs at a time; another is refused while one runs.
- `patterns: "saved"` reports the paused comparison's `checkpoint` too.

```json
{"patterns": "compare", "from_checkpoint": "continue"}
{"patterns": "checkpoint", "control": "pause"}
```

<a id="duplicates-compare-control-outcome"></a>
A `control` says what it did (0.8.62). The answer has `outcome` and a plain `message`, the
words the run controls use:

- `requested`: the running comparison holds (Pause) or ends (Cancel) after the groups it is
  comparing. A Pause asked during its last group still holds it, with every group compared;
  Continue then only saves.
- `cancelled`: no comparison was running, and the paused one's progress was discarded.
- `already_cancelling`: a Cancel is on its way, so a Pause doesn't replace it.
- `already_completed`: too late; every group was compared and the comparison is saving.
- `already_finished`: no comparison was running (and none was paused, for a Cancel).

Each request belongs to the comparison running when it was made. A comparison that is starting
honours one made for it before its first group, and never sees one left for an earlier
comparison. `requested` is true only for `requested`.

Use `library.duplicates.plex_facts.refresh` with the current `comparison_id` to read Plex ratings,
play counts and static audio playlist membership for those copies. Use an operation run to pause,
continue or cancel. The previous snapshot remains visible until the read finishes. The `plex` subset
uses that saved evidence for ratings and membership and returns `plex_facts_observed_at`.
Smart playlists aren't counted. This operation does not change files or Plex.

`library.duplicates.remove.batches.preview` can take `pattern` instead of `paths`.
`pilot` defaults to true and uses `duplicate_copies_pattern_pilot_groups` (50).
`pilot: false` previews the full pattern. Supply `comparison_id` to bind the selection
to the comparison shown. The preview checks the current groups, their exact changes and recovery
capacity before confirmation. Execute uses the batches and confirmation from that preview.
History can undo the completed batches as one run.

`library.duplicates.exclusions.remember` takes two current Library `paths` to keep apart
across comparisons and removal previews. It binds both files by path, size and exact bytes,
and changes only the library database. `library.duplicates.exclusions.list` pages those marked
pairs with a limit from 1 to 250. `library.duplicates.exclusions.forget` takes one `exclusion_id`. A new comparison
is needed after either change. The removal still uses its own preview and confirmation.

`library.duplicates.waveforms` takes one to nine exact Library `paths`. It returns the first
30 seconds of peak levels in half-second bins using local FFmpeg. Failed measurements have no
peaks. The operation never writes files or sends audio anywhere.

For a single proven group held by the album scope, `library.duplicates.remove.preview` accepts
`allow_other_albums: true` with the group's exact paths and ID. Repeat the option on execute.
The preview records the exception, the saved policy stays in place, and whole albums stay
together. `duplicate_copies_offer_album_override` controls whether this option is offered.

A copy that you made in the Sound workshop has `own_copy_of` (the song it is a copy of) in its
group. With `duplicate_copies_sound_workshop` = `leave_alone`, the default, it is always `kept`. To
remove it, name its path in `remove_own_copies` of `library.duplicates.remove.preview` and of
execute. `sound` says what the workshop did to a file: `mark` (`keeps`, `changes`, `adds`),
`changed`, `steps`, `original` and `description`.

Items:

```json
{"group_id": "dup-0c3f2a7d61b0e4f95a12", "status": "copies",
 "proof_kind": "identical_audio", "proof_label": "identical audio (the audio payload digest, tags excluded)",
 "proofs": [{"paths": ["D:\\Music\\Main Library\\...\\Love Shack.mp3", "D:\\Music\\Device Copies\\...\\Love Shack.mp3"],
             "kind": "identical_audio"}],
 "folder_relation": "cross_folder", "album_relation": "same_album", "member_count": 2,
 "members": [{"path": "...", "record_id": 101, "size_bytes": 7712345, "modified_time_ns": 0,
              "format": "mp3", "lossless": false, "bitrate_kbps": 192, "duration_seconds": 321.5,
              "sample_rate": 44100, "channels": 2, "integrity": "pass",
              "integrity_source": "checked_in_memory",
              "integrity_checked": {"how": "checked_now", "at": null},
              "location": "D:\\Music\\Main Library", "tag_status": "none", "tag_reason": "not_reviewed", "tag_operation_id": null,
              "standard_name": 4, "rendered_name": "The B-52's - Love Shack.mp3", "title": "Love Shack", "artist": "The B-52's", "album": "Cosmic Thing",
              "fingerprint_digest": null, "recording_id": null, "file_sha256": "...",
              "audio_sha256": "...", "rank": 1, "kept": true,
              "reasons": ["192 kbps", "passes the integrity audit", "under D:\\Music\\Main Library",
                          "tags not reviewed", "standard name"], "decided_by": "location"}],
 "kept_path": "...", "kept_because": "The copies' audio ranks equal; this copy has the preferred location.",
 "remove_paths": ["..."], "bytes_freed": 7712345,
 "carry": {"source_path": "...", "kind": "written", "write_operation_id": "...",
           "values": {"title": "Love Shack", "artist": "The B-52's", "album": "Cosmic Thing", "...": "..."},
           "musicbrainz": null, "changes": [{"field": "album", "from": "Hits", "to": "Cosmic Thing"}],
           "enabled": true},
 "removable": true, "not_removable": [], "reasons": [], "notes": []}
```

- **`tag_status`** is `written` (the file's current bytes are a committed write whose lineage
  includes a Review write), `verified` (its latest decision is "Verified correct as is") or `none`
  (`tag_reason` `not_reviewed` or `changed_since_write`).
- **`integrity`** is the stored audit's class (`pass`, `attention`, `repairable`, `fail`, `damaged`,
  `not_checked`); a kept copy never audited is checked in memory (`integrity_source`
  `checked_in_memory`, bounded reads, nothing stored).
- **`integrity_checked`** says how fresh the verdict is. Its `how` is one of:
  - `checked_now` (read by this call);
  - `reused_unchanged` (read by an earlier audit of this process and reused because the inventory
    record is the same and the file still has the size, modification time, file id and volume it had
    then; `integrity_checks_reused` counts them; a removal preview or execute never reuses one);
  - `stored_audit` (stored by the Library's integrity audit; a scan that finds the file changed
    resets it);
  - `not_checked`.

  Its `at` (ISO 8601) is when the earlier audit read the file or the Library's audit stored the
  verdict (null for `checked_now` and `not_checked`).
- **`standard_name`** is 4 (exactly `rendered_name`, the name `naming_template` renders from the
  copy's tags), 3 (a name holding its words: "01 AC-DC - Hells Bells.mp3" for "AC_DC - Hells
  Bells.mp3"), 2 (no copy marker, plain typography), 1 (no copy marker) or 0 ("-Copy(1)", " (2)",
  " - Copy").
- **`decided_by`** names the criterion that put the kept copy first (on the kept copy: against the
  runner-up): `lossless`, `bitrate`, `integrity`, `location`, `tags`, `standard_name`, `path`; and
  `origin` when one of the copies was made from another file; and `reach` (0.9.9, detailed model:
  the lossless copy whose measured audio reaches higher, just before `path`).
- **`made_from`** (0.9.9) is null, or the lossy file that a lossless copy was made from, by
  BeatNeat's conversion journal: `codec`, `bitrate_kbps` and `description` in words. Such a copy has
  `lossless` false and `format_class` `lossy`. A measured cutoff never sets it.

`not_removable` codes:

- `proof_below_required` (setting `duplicate_copies_required_proof`);
- `kept_copy_damaged`;
- `kept_copy_unreachable` (the kept copy's storage did not answer while it was checked; compare
  again when it answers);
- `same_file_as_kept`: a copy to remove is another name of a kept copy's file (a link, a hard link,
  a folder junction, or a mapped drive and its network name, by the device and file index `os.stat`
  gives each name). The preview refuses the group, with the names in `detail.same_file`, and the
  execution checks each copy again just before its move, listing a match in `failed` with that
  reason;
- `different_albums` (setting `duplicate_copies_album_scope`; a kept copy that receives carried
  values counts with their album);
- `kept_copy_lossy` (0.9.9: a lossless copy would go for a lossy one; name the copy to keep in
  `keep`);
- `kept_copy_origin_unclear` (0.9.9: the kept lossless copy may have been made from a lossy file, and
  a removed copy would win if it was; or both copies count as lossy, BeatNeat made one of them, and
  only a measured cutoff speaks for the kept one; name the copy to keep in `keep`);
- `kept_copy_detail_unproven` (0.9.9: the kept copy wins only by a higher bit depth or sample rate
  that no decoded profile proves; run `library.audio_quality.analyze`, or name the copy to keep);
- `kept_copy_flawed` (0.9.10: the kept copy is known to be damaged and a copy known to be whole
  would go; name the copy to keep in `keep`);
- `kept_copy_unmeasured` (0.9.10: nobody analysed the kept copy, and an analysed, whole copy would
  go; run `library.audio_quality.analyze`, or name the copy to keep);
- `sound_changed_copy` (0.9.11: the Sound workshop changed the sound of one of the two copies, so
  nothing shows which one is better; name the copy to keep in `keep`);
- `own_copies` (0.9.11: the other files are copies made in the Sound workshop, which
  `duplicate_copies_sound_workshop` = `leave_alone` leaves alone; name those to remove in
  `remove_own_copies`);
- `carry_version_differs` (the removed copy's reviewed title names another version than the kept
  copy's; with the carry setting on).

`keep_separate` and `unproven` items list `reasons` (`[{"code", "message", "detail", "paths"}]`):

- `version_differs`, `duration_differs` (`difference_seconds`), `mono_stereo`, `title_differs`,
  `artist_differs`;
- `different_album_tracks` (two positions of one album, never copies even as identical audio: the
  silent tracks of an album);
- `inconsistent_group` and `too_many_candidates`;
- `no_proof` (`without_fingerprint`, `formats_differ`, `audio_differs`);
- `hash_budget_exhausted`, `unreadable` and `audit_failed`.

`summary`: `by_status`, `copies_by_proof`, `files_by_proof`, `by_folder_relation`,
`by_album_relation`, `removable_groups`, `removable_files`, `removable_bytes`, `removable_gb`,
`removable_by_proof`, `removable_by_folder_relation`, `carry_planned`, `carry_refused`,
`not_removable`, `keep_separate_reasons`, `unproven_reasons`, `kept_because`, `kept_location`,
`video_tracks`.

The result also has `clusters_total` (look-alike groups), `inventory_files`, `scanned`,
`next_offset`, `settings`, `hashing` (`limit_gb`, `hashed_gb`, `files_hashed`, `files_over_budget`),
`integrity_checks_in_memory`, `integrity_checks_reused` and `video_tracks`.

<a id="video-tracks-0861"></a>
**Files with a video track** (0.8.61, `duplicate_copies_video_tracks`: `leave_out`, the default,
or `include`, as before). Under `leave_out` a file with a video track (an MP4 or M4A music video)
is never a member of a group: never ranked, kept, removed or swapped. Its tags stay writable.

- The comparison's `video_tracks` (in the result and in the saved comparison's `summary`):
  `setting`, `left_out` (the count), `line` (in words), `files` (the first 20: `path`, `artist`,
  `title`, `codecs`), and how the verdicts were found (`read`, `recalled`, `stored_findings`,
  `unreadable`).
- A file's track list is read once per file version, many at once, with the comparison's
  progress ("Checking files for a video track: N of M."). The result is remembered in
  `file_check_memory` (kind `video_track`) by a process that may write the database. The
  integrity audit's `mp4_contains_video` finding counts too, whatever the file's name.
- `library.duplicates.remove.preview` refuses a named file with a video track in `refused_files`
  (`reason` `video_track`) and never groups it; `library.duplicates.remove.batches.preview`
  reports `video_tracks` (`setting`, `left_out`, `files`). A whole album's units leave such a
  track out.
- The look-alikes view (`duplicates.groups.list`, `duplicates.recycle.*`,
  `duplicates.auto_deduplicate.*`) never lists it as a member.
- The re-audit of past removals gives a removal with such a copy the verdict `video_track`
  (counted in `not_listed`, never actionable); the removal stays as it is.
- Full Auto's damaged-source report (`needs_good_copy`) never offers such a copy as a replacement:
  it is left out of `candidates` and counted in `left_out_video`.
- `library.inventory.list` with `pipeline` `video_track` lists the files known to hold one
  (Library's State filter With a video track).
- **Matroska and WebM** (0.8.62): their videos stay out under `include` too (read-only rows),
  and a Matroska or WebM file whose track list cannot be read is left out until it can be
  checked, under either setting. `video_tracks.unknown` counts the files left out that way
  (each file's `unknown` is true), and `line` says so. A removal's plan and its batches need a
  verdict for every file of a format with a track reader: one whose track list cannot be read
  on the removal's own re-read is refused in `refused_files` (`reason`
  `video_track_unknown`), never taken as a file without a video track.

**`library.duplicates.remove.preview` / `.execute`** take:

- `paths` (2-1,024: every file of the groups; the files form the groups, nothing outside them is
  considered; a file that is hidden or outside the saved folders comes back in `refused_files` as
  `not_current_inventory`);
- optional `group_ids` (1-256: only these groups; the others are listed in `not_selected`, ids no
  group has in `missing_group_ids`);
- `synchronize_plex` (default true);
- for execute, the preview's `confirmation_id`.

The preview returns `groups` (removable, the audit's shape plus `refused`, `refusal_detail`,
`playlists` and `carry_planned`), `group_count`, `files_removed`, `bytes_freed`, `carries`,
`carry_count`, `refused` (each group's `refused` codes), `refused_by_reason`, `refused_files`
(`not_current_inventory`), `not_grouped`, `playlists` (`status` `read`, `plex_off`,
`not_configured`, `unreadable`, `not_needed`, `removed_copies_in_playlists`), `recovery_capacity`
and `undo`. `removal_destinations` maps each audio path to `windows_recycle_bin` (the system
Recycle Bin or Trash) or `managed_recovery`. `companions` lists each companion's destination.
`recovery_need` counts the audio copies going to recovery, companion backups and backups for
writes to the kept copies. `recovery_capacity` reports whether those writes fit. Execute checks
space again before it writes.

Group refusals add to the audit's codes: `changed_since_scan`, `unavailable`, `carry_refused` (with
the write-readiness detail), `backup_directory_required`, `playlist_carry_off`,
`playlists_unreadable`, `kept_copy_outside_plex`, `not_a_duplicate`. The confirmation binds every
group's kept and removed copies (path, size, modification time and the digests the proof read), each
destination, the carry values and the settings. A change refuses the execute ("Preview again").

**Keep a copy you choose**: `keep` maps a `group_id` of this plan to the path of the copy kept
instead of a ranked one, on both the preview and the execute (pass the same mapping). The choice
replaces the kept copy of its own format class only. With one copy per format class
(`duplicate_copies_keep_per_format_class` = `per_format_class`, the default) the other class's kept
copy stays kept and its copies still go to it: when the ranking keeps FLAC A and MP3 B and you
choose FLAC C, C and B are kept and A and the other copies are removed; a choice in a class that
kept nothing is kept in addition to the ranked copies.

With `single_best` the chosen copy is the one copy kept. The copies of the chosen copy's class
(every other copy with `single_best`) are removed in its favour; the reviewed-tags carry, the
user-data carry and the playlist successors are planned for the chosen copy as for a ranked one, and
the choice is bound into the confirmation. `kept_because` then reads "You chose this copy; Love
Shack.mp3 is kept as the best MP3 copy." (or "You chose this copy." alone).

Each group and the execute's group outcomes carry `kept_by` (`ranking` or `you`, also in the audit),
each removal journal event `duplicate_kept_by`. A group the whole-album rule decided is refused
`keep_choice_whole_album` (every copy kept); a `group_id` the named files do not form, a path that
is not one of `paths` or a file outside its group refuses the preview (400 on HTTP).

Name fewer files to keep more copies: a copy left out of `paths` is not considered. The group id of
a subset of the audit's group comes from the preview of that subset.

**Check a group's bytes**: `duplicates.verify` takes `paths` (at least two current
Library files, such as the copies of one `library.duplicates.audit` group) instead of
`fingerprint_digest`, and hashes them the same way (HTTP `POST /v1/duplicates/verify` with
`{"paths": [...]}`; the result has `named_paths` true and an empty `fingerprint_digest`). The
desktop's Duplicates workspace uses it for **Check the bytes match**, and plans the selected
group's removal with `library.duplicates.remove.preview` (and `keep` for **Keep a different
copy**) before its one confirmation.

```bash
uv run beatneat automation call library.duplicates.remove.preview --input \
  '{"paths": ["D:\\Music\\A\\X.mp3", "D:\\Music\\B\\X.mp3"], "keep": {"dup-0f3c…": "D:\\Music\\B\\X.mp3"}}'
```

The execute result: `run_id` (also `operation_id`), `status` (`completed`, `partial`, `failed`),
`groups` (`group_id`, `status` `removed`/`partial`/`failed`/`carry_failed`, `proof_kind`,
`kept_path`, `carry_operation_id`, `removed`: `path`, `operation_id`, `destination`
`windows_recycle_bin` or `managed_recovery`, `recovery_path`, `size_bytes`; `failed`),
`files_removed`, `files_failed`, `bytes_freed`, `metadata_carry` (the batch writer's shape:
`files`, `file_operation_ids`, `bulk_operation_id`, `failed_files`, `isolated_failures`,
`undo`), `playlist_carry`, `plex_sync` (the sync summary, or `status` `unavailable`/`failed` with
`retry`: `plex.sync.preview` then `.execute` with `paths`, `scan_roots`, `scan_required`),
`refused` and `undo` (`operation: library.duplicates.restore`, `run_id`). Every removed copy has
its own `library.delete` journal operation (`duplicates.restore` restores one).

**`library.duplicates.restore`** takes `run_id` and `undo_metadata_carry` (default true); it
returns `restored` (`path`, `operation_id`, `restore_operation_id`), `recycle_bin` (copies to
restore from the Windows Recycle Bin), `already_restored` (removals an earlier restore reversed;
they are skipped and block nothing), `failed` and `metadata_carry_undo` (per carry operation:
`undone`, `not_undone` with the reason, e.g. its backup was released, or `kept`).

- With Plex on, `plex_rescan` says that Plex was told to read the folders, and `plex_songs` what it
  shows of the restored songs: `status` (`shown`, `waiting`, `incomplete` when Plex refused some of
  the values, `unknown`), `song_count`, `waiting_count`, `with_values_count` and a `message`.
- A song that waits gets its rating, plays, tags and playlist places as soon as Plex lists it. The
  program that writes goes on with that, also after a restart. Activity shows one row for it.

- A copy that can't come back is in `failed`. Every other one comes back, also when one playlist file
  links them all.
- The playlist file gets the lines of the songs that came back. The line of a missing one stays on
  the copy that was kept, and so do the ratings and tags carried for it (`kept`).
- When the missing recovery copy is there again, restore the same run once more: it brings back only
  what is still removed.
- A playlist that can't be put right is left as it is and named in the restored copy's
  `playlists_left` (`path`, `code`, `message`). If a playlist changed outside BeatNeat after a
  substitution, Undo leaves it untouched. `playlist_changed` includes `songs` with the paths to
  check in the playlist editor and `kept_copy` with the path of the copy kept at removal.
  With `playlist_placed` it has the song's line again,
  beside its former neighbor: something else changed the playlist since, so check the place. With
  `playlist_own_lines` another program had saved it, and only the lines of these songs changed there.
  `library.playlists.catch_up.undo` brings back the version before, by its row in Activity. The
  other codes are `playlist_changed` (something else
  changed it since), `playlist_missing`, `playlist_copy_missing` (its saved copy is gone) and
  `playlist_out_of_reach` (its folder is no longer in the Library).
- While another program has a playlist open, or its library folder is away, nothing is restored. The
  error names the playlist. Restore again when it can be opened.

Whole albums are kept together; the fields, codes and `library.duplicates.albums.audit`
are in [whole albums](#whole-albums-kept-together).

| Interface | Audit | Preview / execute / restore |
|---|---|---|
| HTTP | `POST /v1/library/duplicates/audit` | `POST /v1/library/duplicates/remove/preview`, `/remove/execute`, `POST /v1/library/duplicates/restore` |
| MCP | `library_duplicates_audit` | `library_duplicates_remove_preview`, `_remove_execute`, `library_duplicates_restore` |
| CLI | `automation call library.duplicates.audit` | `automation call library.duplicates.remove.preview` (etc.) |

```bash
uv run beatneat automation call library.duplicates.audit --input '{"report": true}'
uv run beatneat automation call library.duplicates.remove.preview --input \
  '{"paths": ["D:\\Music\\Main Library\\A\\X.mp3", "D:\\Music\\Main Library\\A\\X-Copy(1).mp3"]}'
```

`scripts/measure_duplicate_copies.py` runs the same audit on an inventory database opened read-only
and writes the report, the counts and a pilot set (group ids and paths for the preview). With Retain
full albums (`duplicate_copies_keep_whole_albums`) on it applies the whole-album rules like the
report, and the pilot takes every removable group of an album decision together.

`scripts/check_lossy_made_removals.py --database <inventory.sqlite3>` (0.9.9) counts the past
removals that took a lossless file away for one that BeatNeat made from a lossy file, or for one that
won only by its bit depth or sample rate. It says whether the removed file is still in the recovery
folder.

- `kept_file_ends_early` counts kept files with a clear cutoff. That is a hint only, so the check
  compares the audio checksums in the two FLAC headers: `same_audio` means that nothing was lost.
- The database is opened read-only, and the output has counts and operation ids alone.

## Whole albums kept together

By default, a singular track with better characteristics than the same track in a whole album is
kept too; of two or more whole albums the best is kept ([the
rules](../business-logic/duplicate-copies.md#duplicate-albums-0766)). Setting Retain full albums
(`duplicate_copies_keep_whole_albums`; default on; off: copies are decided track by track, documents
show `album_rule: null`; read and changed with `settings.get` / `settings.update` under that key,
the desktop names it "Retain full albums"), `duplicate_copies_whole_album_min_tracks` (4) and
`duplicate_copies_rank_sync_backups_last` (on).

**Members** of an audit or preview group add:

```json
{"album_role": "album_copy",
 "album_unit": {"unit_id": "alb-3f0c9a1d2b7e4c55", "folder": "D:\\Music\\Main Library\\My Music\\Rush\\A Farewell To Kings",
                "album": "A Farewell To Kings", "album_artist": "Rush",
                "discs": [{"disc": 1, "tracks": 6}], "track_count": 6, "files": 6, "whole": true,
                "position": {"disc": 1, "track": 4}},
 "album_decision": "album_removed_whole", "successor_path": "D:\\Music\\Shared Archive\\Rush\\A Farewell To Kings\\04 Cinderella Man.mp3",
 "kept_because": null,
 "removed_because": "This copy is part of the whole album \"A Farewell To Kings\" (Rush, 6 tracks) in ..., which is removed whole: ... is the better whole copy (it has a higher mean effective bit rate) and holds a proven copy of every one of its tracks.",
 "decided_by": "album"}
```

`album_role` is `album_copy`, `loose_copy` or `null` (the rule did not run). `album_decision`:
`album_kept`, `album_copy_removed` (a second copy of a track in the kept album's folder),
`album_removed_whole`, `loose_kept_too`, `loose_removed`, `per_track_kept`, `per_track_removed`.
`decided_by` is `album` when the album rule, not the copy's own audio, decided.

**Groups** add:

- `kept_paths` (two when a whole album's copy and a better loose copy are both kept, or albums only
  partly overlap; `kept_path` stays the best kept copy);
- `album_rule` (`per_track`, `whole_album`, `album_vs_album`);
- `album_cluster_id` (the albums decided together; batch removals by it);
- `album_units`, per whole album of the group:
  - its `album_unit` fields;
  - `decision` (`kept_only`, `kept_best`, `removed_whole`, `overlap_kept`, `blocked_kept`,
    `split_selection`);
  - `album_rank`, `albums_in_cluster`, `beaten_by` / `beaten_by_folder`;
  - `decided_by` / `decided_by_label` (`lossless_share`, `bitrate`, `integrity`, `location`,
    `folder_fit`, `tags`, `standard_name`, `path`);
  - `characteristics` (`lossless_share`, `mean_bitrate_kbps`, `worst_integrity`,
    `integrity_passing_share`, `location`, `folder_fit`, `reviewed_tags_share`,
    `standard_name_mean`, `tracks_ranked`);
  - `detail` (`positions_without_proven_copy`, `files_without_proven_copy`) and `because`.

`kept_because` is the group's decision in words. The album rules add the `not_removable` codes:

- `album_overlap_kept` and `album_and_loose_kept`;
- `album_kept_whole` (nothing left to remove);
- `album_removal_blocked`;
- `album_split_selection` (a preview names only some files of the albums);
- `album_context_incomplete` (an audit page could not reach every copy).

The audit result adds `album_rules` (`enabled`, `min_tracks`, `whole_albums_in_library`,
`context_clusters`, `context_truncated`): a page selects the clusters holding its albums' other
tracks too (at most 2,000 or ten times the page) and lists only its own groups; the report holds
album groups to the end and decides them together.

Of the selected clusters a page compares only those its album clusters (whole albums joined by
proven groups) are decided with, round by round (`context_clusters_compared`); the others cannot
change a page's group, so a page lists exactly what comparing the whole selection listed. Its
progress still counts to the whole selection. The summary adds `by_album_rule`, `album_decisions`
(each album counted once) and `album_copy_decisions`.

**Removal.** A losing album is removed whole or not at all. With `group_ids`, a selection naming
some of its groups takes the others that are within `paths` (`album_extended: true`); when not every
file of both albums is in `paths`, its groups are refused `album_split_selection`; when one of its
groups is refused (changed since the scan, the playlists, the recovery folder, the carry) the others
are refused `album_removal_blocked` (`refusal_detail.album`: `unit_id`, `folder`, `refused_groups`,
`groups_not_planned`). The confirmation binds `also_keep`, each removed copy's successor and every
album's decision.

Each removed copy's successor is the copy it is removed for (a losing album's copy: the kept album's
copy of that track); it is the Plex playlist successor, it is synchronized with Plex, and the
journal event names it (`duplicate_kept_path`) with `duplicate_album_rule`,
`duplicate_album_decision` and `duplicate_album_unit_id`. Execute groups add `kept_paths`,
`album_rule` and `kept_because`; each `removed` entry adds `successor_path`.

**`library.duplicates.albums.audit`** (read-only) takes `run_ids` (optional, 1-256 duplicates
removal runs), `limit` (1-1,000, default 200), `offset` and `report` (every album to
`<data>/reports/duplicate-albums-broken-<UTC>-<id>.jsonl`: a `header`, one `album` line each, a
`summary`). Items:

```json
{"unit_id": "alb-...", "folder": "D:\\Music\\Shared Archive\\Rush\\A Farewell To Kings",
 "album": "A Farewell To Kings", "album_artist": "Rush", "discs": [{"disc": 1, "tracks": 6}],
 "track_count": 6, "files": 6, "whole": true,
 "positions_broken": [[1, 4]], "positions_missing_now": [], "status": "whole_again",
 "status_label": "whole again: every removed track is back", "removal_outcome": "broken",
 "removed_by_album_rule": false,
 "removals": [{"path": "...\\04 Cinderella Man.mp3", "position": {"disc": 1, "track": 4},
               "run_id": "...", "operation_id": "...", "group_id": "dup-...", "removed_at": "...",
               "destination": "managed_recovery", "recovery_path": "...",
               "restored": true, "present_now": true, "restorable": false,
               "restore": {"operation": "duplicates.restore", "operation_id": "..."},
               "kept_path": "D:\\Music\\Main Library\\My Music\\Rush\\A Farewell To Kings\\04 Cinderella Man.mp3",
               "kept_kind": "album_same", "kept_kind_label": "a copy in another whole copy of the same album",
               "kept_album": {"folder": "...", "album": "A Farewell To Kings", "whole": true, "...": "..."},
               "album_rule": null, "album_decision": null}],
 "removal_count": 1, "runs": ["..."], "kept_kinds": {"album_same": 1}}
```

`kept_kind`: `loose`, `album_same`, `album_other`, `unknown` (the inventory no longer lists the
kept copy). `summary`: `removals_scanned`, `runs_scanned`, `albums_broken`, `removals_breaking`,
`by_kept_kind`, `albums_whole_again`, `albums_still_broken`, `removals_still_out`,
`removals_not_in_a_whole_album`, `removals_without_inventory_record`. `next_action` is
`duplicates.restore` while a removal is restorable.

<a id="duplicate-albums-removed-whole"></a>

<a id="duplicate-albums-latest-removal"></a>

**The latest removal decides.** Each removal adds `superseded` (a later duplicates
removal removed the same file again), `superseded_by` (`operation_id`, `run_id`, `removed_at`) and
`outside_selected_runs` (listed because it is a position's latest removal though its run was not
named); a superseded removal is never `restorable`. Each album adds `superseded_removal_count`;
`removal_count`, `kept_kinds`, `removed_by_album_rule` and the summary counts use the latest
removals only; the summary adds `removals_superseded`
([rules](../business-logic/duplicate-copies.md#duplicate-albums-latest-removal-0768)).

<a id="duplicate-carry-compilations"></a>

**Compilation albums are not carried.** With `duplicate_copies_carry_skip_compilations`
(default on) a group's `carry` holds `"held": "carry_held_compilation"`, `held_reason`
(`various_artists`, `compilation_release`, `compilation_series`), `held_reasons`, `held_series`,
`held_message` and `held_detail` (`release_types`, `explicit_approval`,
`kept_copy_compilation`), or `compilation_exception` when it is carried anyway (the kept copy is
on a compilation and a reviewer approved the values). The preview and the result list
`carries_held_compilation` (`group_id`, `kept_path`, `source_path`, `reason`, `reasons`,
`series`, `album`, `album_artist`, `message`) and `carries_held_compilation_count`; the audit
summary `carry_held_compilation` and `carry_held_reasons`
([rules](../business-logic/duplicate-copies.md#duplicate-carry-compilations-0768)).

**Removed whole is not broken.** An album that a run removed whole for a kept whole album, as Retain
full albums intends, has every position missing but is not a break. `removal_outcome` says what the
removals did to an album: `removed_whole` when they took every position and each removal was the
album rule's whole-album removal (`album_decision` `album_removed_whole`) or made for a copy in a
whole album (`kept_kind` `album_same` / `album_other`); `broken` when some positions remained (for
example after a track-by-track removal) or a track went to a `loose` or `unknown` copy. `status`
says what it is now: `whole_again` (no position missing), `removed_whole` (removed whole, every
position still missing; intended), `broken` (a real break, also an album removed whole and then only
partly restored). `status_label` says it in words (`status_labels` in the result). An album removed
whole by the rule:

```json
{"folder": "D:\\Music\\Shared Archive\\Rush\\A Farewell To Kings", "album": "A Farewell To Kings",
 "positions_broken": [[1, 1], [1, 2], [1, 3], [1, 4], [1, 5], [1, 6]],
 "positions_missing_now": [[1, 1], [1, 2], [1, 3], [1, 4], [1, 5], [1, 6]],
 "status": "removed_whole", "removal_outcome": "removed_whole", "removed_by_album_rule": true,
 "status_label": "removed whole: every track was removed for a copy in a kept whole album (intended, not broken)",
 "removals": [{"position": {"disc": 1, "track": 1}, "kept_kind": "album_same",
               "album_rule": "album_vs_album", "album_decision": "album_removed_whole",
               "restorable": true, "...": "..."}]}
```

The summary adds `albums_listed` (every album listed), `albums_removed_whole` (status
`removed_whole`) and `removals_removing_whole` (the removals of albums removed whole);
`albums_broken` counts the albums a removal broke or that are broken now (never one only removed
whole), `removals_breaking` and `by_kept_kind` their removals, `albums_still_broken` the status
`broken`, and `removals_still_out` the removals of still-broken albums that are not back. An album
removed whole stays restorable by each removal's `operation_id`, but `next_action` suggests
`duplicates.restore` only for a still-broken album.

| Interface | Albums audit |
|---|---|
| HTTP | `POST /v1/library/duplicates/albums/audit` |
| MCP | `library_duplicates_albums_audit` |
| CLI | `automation call library.duplicates.albums.audit --input '{"report": true}'` |

## Oversized components in planned removals

**Oversized components** (`library.duplicates.remove.batches.preview`). A component larger than one
batch (1,024 files, 256 groups) is split along its whole albums (`oversized_components` /
`duplicates_batch_oversized`: `split_by_album`, default; `refuse`: listed as `component_too_large`
and not planned). No album is split; one album's copies are joined first; a group whose albums land
in different batches follows `split_groups` / `duplicates_batch_split_groups`: `refuse` (default:
refused, its files held: named so their albums stay whole, never grouped, kept or removed) or
`plan_parts` (each batch decides the copies it holds).

If the removal preview finds more than 256 groups, the planner tries smaller batches that
keep albums together. Any other refusal leaves the batch out of the plan and gives the reason
in `oversized`.

An album larger than one batch is listed in `oversized` as `album_too_large`. The preview adds:

| Field | Meaning |
|---|---|
| `oversized_summary` | `components_split`, `files_in_split_components`, `groups_in_split_components`, `batches_from_split_components`, `groups_spanning_batches`, `groups_refused_spanning_batches`, `groups_planned_in_parts`, `held_files`, `albums_in_split_components`, `albums_holding_held_files`, `components_not_planned`, `files_not_planned`, `groups_not_planned`, `albums_too_large`, `batch_previews_refused`, `attention_needed`, the two modes and `batch_limits` |
| `attention` | Sentences with those counts (empty when everything fit) |
| `split_components` | Each split component: `item_count`, `groups`, `albums_and_loose_files`, its planned `batches`, `groups_spanning_batches`, `held_items`, a sample |
| `groups_spanning_batches` | Up to 500 groups (`code` `group_spans_batches` or `group_albums_exceed_batch`, `status` `refused_held` or `planned_in_parts`, the planned batches, the files); `groups_spanning_batches_truncated` |
| `split_settings` | The two modes this plan used |
| batch `split_component`, `held_paths`, `held_count` | A split component's batch (bound) |
| first batch `plan_oversized` | The plan's `oversized_summary` (bound), which the execute reports |

`library.duplicates.remove.batches.execute` passes each batch's `held_paths` to its execute and
adds `oversized_summary`, `batches_from_split_components` and `held_files`. Execute the batches as
the preview returned them (with these fields): a changed `held_paths` is another plan.

Submit the confirmed batch execution as an operation run to pause or stop at a batch boundary.
Continue uses the saved plan and starts with the first batch that has yet to run. Each remaining
batch must still match its own preview. The continued run uses the same Undo identifier and
reports cumulative outcomes. An interruption inside a batch uses the media journal's existing
recovery path.

## Duplicates during a Plex outage, numbered titles, replacement copies

**Duplicates during a Plex outage, numbered titles, replacement copies.** Under
`duplicates_plex_outage` = `pause_and_resume` a duplicates batches preview checks Plex first. While
Plex does not answer it returns `headline` ("Plex unavailable: ..."), `paused`, `stop_reason`
`plex_unreachable` and `plex_unavailable` (`availability`, `next_steps`) and nothing is planned or
remembered; as an operation run the server resumes it when Plex answers
(`operation_runs_resume_after_outage`). `.execute` pauses at the batch whose re-plan could not read
the playlists (the later batches kept; a resumed run skips the batches that ran).

Under `refuse` the preview still starts with `headline` and `plex_unavailable` (`groups_refused`).
`playlists_unreadable` is never a standing refusal.

**Numbered titles.** `duplicate_copies_numbered_titles` = `distinct_performances` keeps two numbered
titles of one album or show (one song, numbers differing) apart with the reason `numbered_title`
unless their audio is identical.

**Replacement copies.** Under `replacement_copy_search` a tranche receipt's `needs_good_copy`
entries add `recovery_candidates` (`path`, `proof` `same_name_and_length`, `location`
`managed_recovery` or `recycle_bin`, `duration_seconds`, `bitrate_kbps`, `lossless`, `size_bytes`,
`bring_back`) and `searched_outside_library` (each folder's `files` and `truncated`).

<a id="duplicate-quality-0788b"></a>
## Audio-quality profiles

The detailed model and its rules are in [How BeatNeat
works](../business-logic/duplicate-copies.md#duplicate-quality-0788b). A copy's **audio-quality profile** holds its
header facts (codec, bit rate and mode, encoder and preset from the LAME/Xing/VBRI header, sample
rate, bit depth, channels, stereo mode, DRM, a FLAC's MD5 signature) and, decoded with ffmpeg
(`ffmpeg_executable`), its measurements (spectral cutoff and sharpness, effective bit depth, stereo
width, peak, loudness, loudness range, dynamic range, clipped runs a minute, DC offset, dropouts,
silent gaps, abrupt start or end, decoded length, decoder damage and non-conformant frames, the FLAC
MD5 check). Profiles are cached in `audio_quality_profiles` (migration 0073) by path, size,
modification time and `analysis_version` (`audio-quality-v1`). Files are only read: nothing is
written next to them, and a file that changes while it is analysed is not stored.

**`library.audio_quality.analyze`** (writes the database): `paths` (one or more audio files from the Library
or removed copies in the recovery folder), `reanalyze` (ignore a current cached profile),
`decode` (default `duplicate_copies_analysis_enabled`; false reads only the headers); the files
without a current profile are analysed `duplicate_copies_analysis_workers` at a time. Result:
`profiles` (each `path`, `status` `analysed`, `header_only`, `decoder_missing`, `failed` or
`unavailable`, `source` `cache` or `analysed`, `summary`, `transcode`, `encoder_tier`,
`equivalent_kbps`, the `profile`, `not_stored` when the file changed while it was read), `count`,
`stored`, `decode`, `ffmpeg`, `decoder_available`, `analysis_version`, `elapsed_seconds`.

**`library.audio_quality.missing`** (writes the database; best as an operation run): every file of
`scope` without a current profile. The `scope`:

- `duplicate_candidates` (default): the files of the duplicates audit's look-alike clusters, the
  files a ranking compares;
- `library`: every current Library file;
- `past_removals`: the copies past duplicate removals moved to managed recovery, analysed where they
  sit, and the copies kept for them.

Optional arguments: `paths`, `roots` (1-256), `skip_folders` (overrides
`duplicate_copies_analysis_skip_folders`; `[]` skips nothing), `include_failed`, `reanalyze`,
`limit` (one or more), `count_only` (read-only: `in_scope`, `selected`, `already_current`,
`skipped_by_folder`, `not_current_inventory`, `kept_copies_in_scope`, a `sample`).

The run analyses chunks of 64 files with `duplicate_copies_analysis_workers` worker processes; each
chunk is admitted to the research lane as a `library.audio_quality.analyze` of exactly its paths (a
write of other files runs beside it, a chunk a running write names waits). Result: `processed`,
`not_processed`, `stored`, `by_status`, `failures` (up to 200), `lane_waits`, `lane_wait_seconds`,
`elapsed_seconds`, `seconds_per_file_measured`, `worker_processes`, `status` (`completed` or
`stopped`, `stop_reason`), `next_step`. It stops between files on cancel, pause or a drain, and a
resume selects the files still missing:

```json
{"operation": "library.audio_quality.missing", "arguments": {"scope": "duplicate_candidates"}}
```

Cost (a calibration on sample files copied from a network share): header facts 0.002 s a file; a
whole-file decode (`duplicate_copies_analysis_seconds` 0, default) about 2 s a file (median 2.0,
mean 2.1, at most 6.2 for a 60 MB FLAC); three 60 s windows about 1 s. Each worker is a process of
its own (the measurements are pure Python and hold the GIL: three threads analysed 0.57 files a
second, one 0.53): 3 workers (default) analysed 1.18 files a second (about 4,200 an hour), 6
analysed 2.05 and 8 analysed 2.51, reading 13-28 MB/s; the share delivered 73 MB/s to one reader.
`worker_processes` in the result says how many ran.

**In the duplicates operations.** `library.duplicates.audit`, `.remove.preview` and `.execute` rank
with the profiles (`duplicate_copies_quality_model` `detailed`). For a copy without a cached profile
`duplicate_copies_analysis_on_preview` decides: `headers` (default, reads its header in memory; a
cluster's copies 8 at once, about 40 ms each over the share), `decode` (also decodes up to
`duplicate_copies_analysis_preview_max_files` copies a call in memory) or `off` (the inventory's
facts); nothing is stored. Each member adds `quality` (`summary`, `status`, `analysed`, `codec`,
`bitrate_mode`, `encoder`, `encoder_settings`, `encoder_tier`, `equivalent_kbps`, `transcode`, `drm`
and the decoded measurements) and a removed copy `quality_reason` ("the kept copy has fewer decoder
errors (no decoder error; this copy: 2627 non-conformant frame(s))"); `decided_by` names the factor
(`integrity`, `completeness`, `authenticity`, `resolution`, `bitrate`, `encoding`, `level`,
`fingerprint`, `drm`) or the tie-break.

The group adds `quality_model`, the call `quality_profiles` (`mode`, `cached`,
`read_in_this_process`, `headers_read`, `decoded_in_memory`, `decode_budget`, `unavailable`,
`stored` false); the settings bound into a confirmation include `quality` and `analysis`. The
execute's groups add `quality_model` and `kept_quality`, each removed entry `quality_summary` and
`quality_reason`; the removal journal's details `duplicate_quality_model`,
`duplicate_quality_summary` and `duplicate_quality_reason`.

<a id="duplicate-reaudit"></a>

**`library.duplicates.reaudit.preview`** (read-only): each past duplicate removal group ranked again
with today's settings, the copy kept then against the copies removed for it (compared by their
inventory facts and their profiles, measured where they wait in managed recovery).
When several historical whole albums lead to one current album, the comparison ranks the
historical albums separately and produces at most one actionable proposal. A move or removal
whose recorded identity belongs to a different file ends the chain.

The chain reads the identities that renames, Apply and cover writes recorded (size, modification
time and SHA-256). A cover written in place between a rename and a later removal keeps the chain.
A modification time a network share later reports to the whole second still matches.

Reading those journals is the first step of propose, preview and execute. Propose and execute
report it as progress ("Reading past renames and cover writes"), and Pause or Cancel ends it
with nothing written. The process keeps the result while the inventory, the cover counters and every journal it
read are unchanged, so a propose and the preview after it read once. An execute forgets it.

Arguments: `run_ids` (1-256 removal runs, 32-hex), `group_keys` (1-2,000 listed groups), `limit`
(1-2,000, default 200), `offset`, `require_analysis` (default true: a copy without a decoded profile
makes the group `needs_analysis`). Set `approved` to true to preview approved swaps. Include
`group_keys` to preview only those approved swaps. The preview refuses if a named swap lacks
approval or its plan changed.

With `approved` true and no `group_keys`, the preview covers exactly the swaps the executor
carries out: the approved ones whose plan is unchanged.

- `items`, the counts, `group_keys`, the playlist edits and `confirmation_id` cover only those.
- `approval_changed` names the other approved swaps. `not_included` gives each one's copies as
  approved, its current verdict and the note "Changed since you approved; not included."
- A playlist that only a left-out swap would edit asks for no choice.
- When none is unchanged, the preview gives no `confirmation_id`: there is nothing to carry out.
  Find swaps again and approve the updated ones.

The executor chooses the same swaps before it checks the confirmation. Use the `confirmation_id`
of this preview, with its `group_keys` or with `approved` true.

Verdicts:

- `swap`: a removed copy now wins its format class;
- `restore_keep_both`: restore the winner and retain the current copy. This covers a whole album
  beside a better loose copy, a copy of the other format class, and a whole album with tracks
  the historical winner cannot replace.
- `album_swap`: a whole album removed whole now ranks first;
- `kept` and `needs_analysis`;
- `already_restored`, `recycle_bin`, `recovery_missing`, `recovery_changed`, `target_occupied`,
  `no_inventory_record`, `kept_copy_missing`, `kept_copy_changed`, `backup_copy_unproven`,
  `backup_original_mismatch`, `backup_original_unchecked` (counted in `not_listed`).

Backup copies (`duplicate_reaudit_use_backup_copies`: `exact_and_originals`, the default;
`exact_only`; `off`). A removal whose copy is missing from managed recovery, changed there or sent
to the Windows Recycle Bin is looked up at the same relative path in the mirror folders
(`backup_compare_mirror_roots`, else `genre_restore_mirror_roots`), in their order:

- A copy is proven when its size and SHA-256 equal the removal's recorded `size_bytes` and
  `recovery_sha256` (`proof` `size_and_sha256`), or, without a recorded SHA-256, when its size
  matches and its whole fingerprint matches the removed copy's identification print
  (`size_and_fingerprint`).
- A proven copy is judged like a recovery copy: its profile is read at its own path and identity,
  its fingerprint is measured there. Its restore entry has `source` `backup_copy` and
  `backup_copy` (`path`, `mirror_root`, `size_bytes`, `modified_time_ns`, `sha256`, `proof`,
  `note`); the item has `restore_notes` ("Restores from the backup copy in <mirror folder>.") and
  the note in its `reason`; the restored copy in `keep` has `restored_from`, `backup_path`,
  `mirror_root` and `note`. The approval binds the backup copy's identity and SHA-256.
- Under `exact_only` a copy there but not proven makes the removal `backup_copy_unproven`. Each
  item's `album` detail lists `backup_copies` per removal (`recovery_state`, `found`, `unproven`,
  `checked` with each mirror's `outcome`: `absent`, `size_differs`, `sha256_differs`,
  `fingerprint_differs`, `no_fingerprint`, `unreadable`, `proven`).
- Under `exact_and_originals` the first mirror's file there is a backup original.
  Only approved copies can be restored. The backup original stands in
  for the removed copy's audio: its scan facts (counted length, bit rate, sample rate, channels)
  and bounded structural audit are measured read-only and remembered in `file_check_memory` (with
  the `integrity` kind), its profile is read at its own path and identity, its print is measured
  there. It is judged only when its length is within `duplicate_copies_duration_tolerance_seconds`
  of the removed copy's and, where the removed copy's identification stored a print, the prints
  are one recording; else `backup_original_mismatch` (`length_differs`, `fingerprint_differs`) or
  `backup_original_unchecked` (its print not measured yet). The lookup's `original` entry has the
  `outcome` (`judged`, `length_differs`, `fingerprint_differs`, `fingerprint_not_measured`,
  `unreadable`), the `facts`, `removed_duration_seconds`, `tolerance_seconds` and `fingerprint`.
- A judged original's tags count as not reviewed and its own integrity verdict applies. Another
  recording is `different_recording`; a quality win is `swap` (or `restore_keep_both` under the
  album and format-class rules); a win by a tie-break alone is always `tie_break_only`, whatever
  `duplicate_reaudit_skip_tie_break_swaps` says. Its `backup_copy` has `proof` `original`,
  `byte_identical` false and `older_tags` true, and its note ("From your backup in <mirror
  folder>, with its older tags; tags researched after restore. It is not byte-identical to the
  removed copy.") is the item's `restore_notes` entry and ends its `reason`; its `keep` copy has
  `original`, `byte_identical` and `older_tags`. The approval binds its size, modification time
  and SHA-256. Whole albums removed whole are judged from exact copies only.
- The preview adds `files_from_backup_copies`, `files_from_backup_originals` and `backup_copies`
  (`used`, `mode`, `mirror_roots`, counts `proven`, `unproven`, `absent`, `originals_<outcome>`;
  or `reason`). `library.audio_quality.missing` with `scope` `past_removals` includes the proven
  backup copies and, under `exact_and_originals`, the backup originals.

Remembered prints: the fingerprints the proof checks measure with fpcalc (at most 256 per page)
and the files fpcalc could not read are stored in `file_check_memory` by file identity, by a
process that may write the database. `proof_prints` counts `measured`, `measured_before`,
`measure_failed`, `failed_before`, `not_measured_limit` and says `remembered`.

Result: `groups_total`, `groups_compared`, `by_verdict`, `verdict_messages`, `actionable_count`,
`files_restored`, `files_removed`, `items` (each `key`, `kind`, `run_id`, `group_id`, `verdict`,
`reason`, `kept_then`, `restore`, `remove`, `removed_then`, `proof_kind`, `copies`), `next_offset`,
`confirmation_id` and `preview_id` (null when nothing is actionable), `settings`, `undo`,
`next_step`.

**`library.duplicates.reaudit.proposals`** lists saved proposals by state, outcome and ranking
reason. Optional `pattern` selects the reason, such as `decoder_errors`, `repairable_bitrate`,
`whole_albums` or `different_recording`. `pattern_counts` includes all matching proposals for
the selected states and outcomes, across pages. Proposals saved by earlier versions show
`unclassified` until Find swaps compares them again. Ranking reasons are display evidence.
Approval and execution still check the exact proposal plan.

The desktop's sample queue plays up to five visible waiting swaps through its local player.
It plays 30 seconds of the copy kept then and 30 seconds of the copy preferred now. The
recovery copy must match the size and SHA-256 recorded in its completed removal receipt.
Sample playback is listed under desktop-only interactions in `system.capabilities`.

**`library.duplicates.reaudit.execute`** (writes media and the database; `confirmation_id`, the same
arguments, `synchronize_plex` default true; at most 256 items and 1,024 files): plans again and
refuses `changed since the preview`; restores each actionable item's removed copies
(`duplicates.restore`, verified, never overwriting) or copies them from their proven backup copies
(staged beside the original path, SHA-256 verified after copying, published without replacing,
the inventory record's path and status back; the backup copy is only read; journaled as
`duplicate_restore` with `source` `backup_copy` and `reaudit_run_id`), copies their profiles to
their original paths,
fingerprints them again when fpcalc is available, then passes the restored and the kept copies to
`library.duplicates.remove.preview` and `.execute` under the re-audit's `run_id` as `batch_run_id`.
A Pause or Cancel (a run's, or `is_cancelled`) ends the batch before the next item; since 0.8.62
every item already started is finished first (fingerprinted, its copies removed and repaired),
so `status` `stopped` never leaves both copies of a swap in the Library. The items not started
keep their state (approved or waiting) for a new preview.
Result: `run_id`, `status`, `items` (each `restored`, `restore_failed`, `removal`),
`files_restored`, `files_from_backup_copies`, `files_fingerprinted`, `files_removed`,
`restore_failed`, `duplicates_removal` (the removal's own result), `undo`
(`library.duplicates.restore` with `run_id`: the copies it removed come back, then the copies it
copied from backup copies go to the recovery folder through `library.delete`, reported under
`backup_restores_undone`). A backup original is copied the same way but keeps its own bytes and
time; its record's identification is reset (`duplicate_restore` details `original` true,
`byte_identical` false, `removed_size_bytes`, `removed_sha256`), the file is scanned again, the
removal of its swap runs without the metadata carry (`duplicates_removal.metadata_carry` `off`;
with other swaps the removals are joined under `parts`), and the result lists it in
`files_from_backup_originals` and `needs_research.backup_originals`; no tag is written. A group
the removal
refuses keeps both copies. Submit it as an operation run (`all_new_confirmation`: a resume needs a
new preview).

To carry out named approved swaps, pass the same `group_keys` and `approved` as in the preview.
With `approved` true, the executor rechecks the approvals under either duplicate re-audit mode.
For one confirmation, preview the exact named `group_keys` and pass the same keys and
`confirmation_id` with `confirm_review: true`. The executor records approval for the matching
review proposals in a single transaction, then uses the regular swap path. This requires managed
recovery for local removals and `duplicate_reaudit_confirm_review` enabled.

## A removed duplicate's user data

The behavior by area; the rules and settings are in [How BeatNeat
works](../business-logic/duplicate-copies.md#duplicate-user-data-0798a):

| Area | Behavior |
|---|---|
| `library.duplicates.remove.preview` | `user_data` (`status`, `mode`, `settings`, `plex`: `read` / `plex_off` / `not_configured` / `unreadable`, `file_frames`, `targets`, `plex_carries`, `frame_writes`), `user_data_carries` (per retained copy: `target_path`, `target_reason`, `removed_paths`, `plex` with `rating` `{before, after}`, `plays_to_add`, `plays_capped`, `tags_to_add`, `tags_not_carried`, `skips_not_carried`, `shared_identity`, `sources`; `plex_target`; `file_frames` with `plan`, `changes`, `not_carried`; `file_write` `with_metadata_carry` / `frames_only`; `notes`, where `user_data_target_not_in_plex` lists the `removed_paths` that have the data) and `user_data_carry_count`; each group adds `user_data`; refusals `user_data_unreadable`, `user_data_target_not_in_plex`, `user_data_file_unreadable`, `user_data_write_refused` (`refusal_detail.user_data`). The planned carries are bound into the confirmation |
| `library.duplicates.remove.execute` | `user_data_carry` (`status`, `mode`, `carries`: `carry_id`, `state` `CARRIED` / `PARTIAL` / `FAILED`, `applied` `{rating, plays_added, tags}`, `frames_written`, `failures`, `verification`, `compensation`; `counts`); a group whose carry failed under `carry_or_refuse` has status `user_data_carry_failed` and keeps its copies; groups add `user_data_carry_ids`; the removal events add `duplicate_user_data` (`plex`, `file_frames`) and `duplicate_user_data_carry_id` |
| `library.duplicates.restore` | `user_data_carry_undo` (per carry `result` `undone` / `undo_failed` / `nothing_to_undo` / `kept`, `undone`, `failures`, `notes`); a run with carries but no removal is accepted |
| `library.recovery.restore.execute` | `user_data_carry_undo`: a carry is undone once every removal naming it is back (`kept` otherwise) |
| `library.recovery.restore.undo.preview` / `.execute` | `gives_back` (`ratings`, `tags`): what the restore took from each kept copy and gets back; a rating changed since stays (`notes`) |
| `library.duplicates.user_data.audit` (read-only) | `backup_path` (required; a bare file name is a backup in `plex_database_folder`, and the live database's own names are refused there), `fallback_backup_paths` (older backups, newest first: a removed copy the first backup lacks is looked up in each in turn; each item names its `backup`), `account_id` (1), `run_ids`, `statuses`, `limit` (1-5,000), `offset`: `fallback_backups` (each backup's facts and `found`), `backup` (`tracks`, `accounts`, `settings_columns`, `tags_readable`, `parts_mapped`, `parts_outside_mapping`, `path`, `size_bytes`, `modified_time_ns`, `name`), `plex` (`live`, `status`, `targets_in_plex`), `counts` (each status, `targets`, `actionable_targets`, `bound_targets`, `rated`, `played`), `items` (`removed_path`, `removal_operation_id`, `run_id`, `group_id`, `destination`, `recovery_path`, `target_path`, `target_reason`, `status`, `message`, `backup`, `removed_plex`, `removed_frames`, `frames_source`, `target_plex`, `plex_plan`, `frames_plan`, `styles_not_carried`), `statuses`, `limitations`, `next_step` |
| `.restore.preview` / `.restore.execute` | the preview adds `confirmation_id`, `targets`, `target_count`, `truncated`, `effects`; the execute re-plans (any change of the removals, the backup's size and time, the retained copies or the settings refuses) and returns `run_id` / `operation_id`, `status`, `counts` by state, `items` and `undo` |
| `.restore.undo`, `.journal` | the undo takes the run's `operation_id`; the journal lists `runs` and `entries` (`started`: `origin` `removal` / `restore`, `removed` with what each held, `plex_target`, `plex_plan`, `frames`, `write_operation_id`; `outcome`: `applied`, `failures`, `verification`) |
| `library.duplicates.remove.batches.preview` | A group refused `user_data_unreadable` is transient like `playlists_unreadable`: never a standing refusal, counted in the `headline` (`plex_unavailable.groups_refused`), and under `duplicates_plex_outage` = `pause_and_resume` the preview pauses (`paused`, `stop_reason` `plex_unreachable`) while Plex does not answer; the runs server resumes it |
| `settings.get` / `settings.update` | The six settings `duplicate_copies_carry_user_data`, `duplicate_copies_user_data_target`, `duplicate_copies_user_data_rating`, `duplicate_copies_user_data_play_counts`, `duplicate_copies_user_data_tags`, `duplicate_copies_user_data_file_frames` |

Plex calls the carry makes (all through the client's bounded, token-scoped transport):
`GET /library/metadata/{ids}` (user data),
`PUT /:/rate?key=&identifier=com.plexapp.plugins.library&rating=` (0-10, -1 clears),
`GET /:/scrobble` and `GET /:/unscrobble`, and `PUT /library/sections/{key}/all` with
`collection[i].tag.tag` / `label[i].tag.tag` (the existing tags sent first) or
`collection[].tag.tag-` to remove, and `collection.locked`. Limitations: Plex has no setter for a
play count or a last-played time (plays are scrobbled, at most 1,000 per retained copy; the
last-played time becomes the carry's), nor an endpoint that adds skips; the API acts for the token's
account.

Restoring past removals: copy a Plex database backup (for example
`com.plexapp.plugins.library.db-YYYY-MM-DD`) to a local folder and write a request file holding
its path:

```json
{"backup_path": "D:\\Restore\\plex-db\\com.plexapp.plugins.library.db-2026-01-15",
 "fallback_backup_paths": ["D:\\Restore\\plex-db\\com.plexapp.plugins.library.db-2026-01-12"]}
```

```powershell
uv run beatneat automation call library.duplicates.user_data.audit --input-file audit.json
uv run beatneat automation call library.duplicates.user_data.restore.preview --input-file audit.json
```

then run `library.duplicates.user_data.restore.execute` with the preview's `confirmation_id` and the
same `backup_path`; `library.duplicates.user_data.restore.undo` with the result's `operation_id`
takes the run back.

## Playlist entries of removed duplicates

When duplicates are removed, playlist entries that point to a removed copy are repaired: each
points to the retained copy instead, by default the highest-quality (lossless) one, optionally the
smaller lossy one.

**The target** (`duplicate_copies_playlist_target`). `lossless` (default): the best retained
lossless copy (the quality model's highest; the copy the removal named for this copy wins within
the class, so an album rule's choice stands), else the copy it was removed for; `lossy`: the best
retained lossy copy, else that copy; `same_class`: the retained copy of the removed copy's own
format class. Every removal path uses it (`library.duplicates.remove.execute`, the
planned batches, the re-audit's swaps, whole albums removed whole): the playlist carry gives each
entry to that copy (at its position; never a second copy of an item); it is bound into the
removal's confirmation; the journal records `duplicate_playlist_target`,
`duplicate_playlist_policy` and `duplicate_retained_paths` (every copy kept, with its format class
and rank), and each removed entry of the result `playlist_target`. The kept copies' sync includes
the target.

**Past removals.** `plex.playlists.duplicate_removals.audit` (read-only; `playlist_keys`, `limit`
1-5,000 default 500, `offset`) reads every static playlist once. A stale entry points to a copy a
duplicates run removed (journaled, not restored) whose file is gone from its path, or, for an item
whose file Plex no longer names, to an item the playlist carry captured for such a removal. Its
target follows the setting among the copies the run kept that are still Library files (for an older
journal that names only the copy each removed copy was removed for, the group's named copies are the
candidates).

Actions: `replace`, `remove_stale` (the playlist holds the target already), `target_not_in_plex`
(synchronize the target first), `no_retained_copy`. The result's `counts` (`playlists`, `entries`,
`removals_not_restored`, `stale_entries`, per action, `actionable`, `bound`), `items` (playlist,
position, entry id, stale item, removed path and run, target path, reason and rating key, retained
copies, action) and `open_duplicate_carries` (open carries of removed copies:
`plex.playlists.carry.*`). The tool manages no local playlist files (it only exports M3U8 reports).

**The repair.** `.repair.preview` (`playlist_keys`) binds every change (at most 2,000 a run) and
lists it, with `not_changed`. `.repair.execute` (`confirmation_id`, `playlist_keys`) re-plans (any
change refuses), then per change journals `STARTED` (the entry, its position, neighbours, the
target), adds the target, moves it right after the stale entry and removes the stale entry
(`replace`), or removes the stale entry (`remove_stale`), reads the playlist back and journals
`EDITED` (new entry, position, verified) or `FAILED`. Result: `run_id`/`operation_id`, `counts`
(`replaced`, `removed_stale`, `failed`, `changed`), `items`, `undo`. `.repair.undo`
(`operation_id`) removes each added entry and puts the stale item back after its recorded
neighbour while Plex still has it (`UNDONE`, or `UNDO_FAILED`, which may be undone again).
`.journal` lists the runs and edits. Playlist edits are serialized with the playlist carry.

`POST /v1/plex/playlists/duplicate-removals/audit` with `{"limit": 100}`;
`POST /v1/plex/playlists/duplicate-removals/repair/preview` with `{}`, then
`POST /v1/plex/playlists/duplicate-removals/repair/execute` with `{"confirmation_id": "..."}`;
`POST /v1/plex/playlists/duplicate-removals/repair/undo` with `{"operation_id": "..."}`; MCP
`plex_playlists_duplicate_removals_audit`; `automation call
plex.playlists.duplicate_removals.audit`. Desktop users can open **Duplicates > More > Repair
playlists**.

## The re-audit's churn

**The re-audit's churn** (`duplicate_reaudit_skip_tie_break_swaps`,
`duplicate_reaudit_skip_truncated_frame_only`; both default true). A past removal group whose
removed copy would rank first only by a tie-break (every quality factor tied; the location,
folder fit, tags, standard name, reach or path decided) is `tie_break_only`; one whose kept copy loses
only because of a truncated final frame (with every such frame counted as repaired the kept copy
still ranks first; only while `truncated_frame_handling` is `repair`) is `truncated_frame_only`.
Both are counted in `by_verdict`, `not_listed` and `skipped` (`{"tie_break_only": n,
"truncated_frame_only": n}`), never listed as items or restored; `skip_settings` echoes the two
settings, and the confirmation binds them only when one is off. `.execute` adds `needs_research`
(`count`, `paths`, `note`, `next_step`: `library.deep_research` with those paths): the restored
copies that came back with the raw tags they had when removed, because the duplicates removal
did not carry the reviewed metadata onto them (a group whose removal carried it,
`carry_operation_id`, is not listed); each restored entry adds `needs_research` (true or false).

`PATCH /v1/settings` with `{"changes": {"plex_various_artists_split_repair_scope": "all"}}` repairs
every split, decided or not; `POST /v1/plex/various-artists-splits/audit` with `{"limit": 50}`
returns both lists; MCP `settings_update`, `plex_various_artists_splits_audit`,
`library_duplicates_reaudit_preview`; `automation call settings.update --input-file ...`.

**[Automation](../automation.md)** · Previous: [Artwork and covers](artwork-and-covers.md) · Next: [Tags, names and identifiers](tags-names-and-identifiers.md)
