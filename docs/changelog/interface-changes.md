# Changes for scripts, the API and MCP

**[Changelog](../../CHANGELOG.md)** · [Automation](../automation.md)

What a program that uses BeatNeat can meet in a new version. The terminal, the HTTP API and MCP
share the operations, so one table serves all three.

- **New arguments** are optional, unless the table says otherwise.
- **New fields and values** are the names that an operation's description has gained. Programs should
  ignore a field or value that they don't know. Some of them BeatNeat gave before and describes only
  now.
- **Breaking** marks what can stop a program that worked before.

The tables come from the generated [operation reference](../automation.md#operation-reference), with
`scripts/interface_changes.py`.

## 0.9.13

All 656 operation names still work. The 32 additions bring the catalog to 688.
Several Tools tasks now share one page. Scripts keep using their separate operations.

- **Breaking response change.** `library.intake.run` can now write media if the person
  has given permission for that folder in the desktop app. It returns a run record.
  Use `run_id` to follow the run and check `status` before reading `result.count`,
  `result.folders` and `result.cancelled`. Remove dependencies on `media_changed`,
  `scope_count` and `verdicts`. For individual songs use `library.intake.arrivals.list`.
  See [Inbox](../automation/library.md#inbox).
- **Kept copies.** Supply the same `kept_paths` at preview and execution. Check
  `changed_groups` and `left_out_groups` before confirming a removal.
- **Playlists.** Keep `addition_id` from the result or Activity to preview Undo of
  the entries that still match. A nightly copy cannot accept additions.
- **Albums in one file.** `library.split_album.find` lists long FLAC and WAV files with a cue sheet,
  `.preview` shows the songs, `.execute` writes them all or none, and `.undo` takes them back.
- `library.convert_formats.undo` refuses a single song of a split. Undo the whole split.
- **A music folder that moved:** `library.moved_folder.*` finds it, compares the two places, takes
  the songs over and undoes that. Read
  [A music folder that moved](../automation/library.md#a-music-folder-that-moved).
- **After a takeover,** `duplicates.restore` and `library.duplicates.restore` answer with the `path`
  where the song is now. An Undo of a change from before the takeover is refused, and the message
  names the new folder. `history.activity` says so in `undo_unavailable_reason`.
- **During a takeover or its Undo,** every other write answers `writer_busy` (HTTP 503 with
  `Retry-After`), and the message says how long it takes.

| Operation | New arguments | New fields and values |
|---|---|---|
| `artwork.album_covers` (new operation) | `key` (needed) |  |
| `history.activity` |  | `addition_id`, `undo_unavailable_reason` |
| `library.albums.why_split` (new operation) | `title` (needed) | `ambiguous`, `away`, `changed`, `cures`, `differences`, `leave`, `plex`, `reasons`, `saved`, `songs`, `splits`, `suggestion`, `tracks` |
| `library.duplicates.exclusions.remember` | `kept_paths` |  |
| `library.duplicates.remove.batches.execute` | `kept_paths` |  |
| `library.duplicates.remove.batches.preview` | `kept_paths` | `changed_groups`, `left_out_groups`, `remove_paths` |
| `library.duplicates.remove.execute` | `kept_paths` |  |
| `library.duplicates.remove.preview` | `kept_paths` | `changed_groups`, `left_out_groups` |
| `library.intake.answer.execute` (new operation) | `confirmation_id` (needed) | `message`, `status` |
| `library.intake.answer.preview` (new operation) | `keep` (needed), `song` (needed), `tags` (needed) | `confirmation_id`, `effects`, `incoming`, `library`, `status`, `target` |
| `library.intake.arrivals.list` (new operation) | `by_run`, `folder`, `limit`, `offset`, `state` | `answer`, `compare_path`, `items`, `library_path`, `path`, `question`, `total` |
| `library.intake.folders.list` (new operation) |  | `allowed`, `arrived_today`, `asks`, `choices`, `count`, `ended`, `folder`, `given`, `given_at`, `items`, `name`, `new`, `none`, `now`, `own`, `permission`, `problem`, `songs`, `withdrawn`, `works_by_itself` |
| `library.intake.folders.update` (new operation) | `choices` (needed), `folder` (needed) | `allowed`, `asks`, `ended`, `given`, `given_at`, `name`, `new`, `none`, `now`, `own`, `permission`, `problem`, `saved`, `withdrawn`, `works_by_itself` |
| `library.intake.pause` (new operation) | `folder` (needed) | `paused` |
| `library.intake.permission.preview` (new operation) | `folder` (needed) | `asks`, `given_in`, `key`, `may`, `never`, `new`, `problem`, `text` |
| `library.intake.permission.withdraw` (new operation) | `folder` (needed) | `allowed`, `asks`, `choices`, `ended`, `given`, `given_at`, `name`, `new`, `none`, `now`, `own`, `permission`, `problem`, `withdrawn`, `works_by_itself` |
| `library.intake.resume` (new operation) | `folder` (needed) | `paused` |
| `library.intake.run` | `folder` | `folders`, `result`, `run_id`, `status`, `media_changed` (**breaking:** gone), `scope_count` (**breaking:** gone), `verdicts` (**breaking:** gone) |
| `library.intake.status` (new operation) |  | `filed`, `folders`, `progress`, `removed`, `total`, `waits` |
| `library.intake.undo.execute` (new operation) | `confirmation_id` (needed) | `count`, `left`, `status` |
| `library.intake.undo.preview` (new operation) | `run_id` (needed), `song` | `confirmation_id`, `items`, `left`, `status` |
| `library.moved_folder.compare` (new operation) | `new_folder` (needed), `old_folder` (needed), `depth` | `changed`, `claimed`, `compared`, `comparing`, `counts`, `empty`, `extra`, `full`, `gone`, `links`, `missing`, `move_id`, `names`, `old_place`, `out_of_reach`, `record`, `same`, `same_folder`, `sample`, `state`, `still_there`, `unproven`, `unreadable`, `unsure`, `waiting` |
| `library.moved_folder.find` (new operation) |  | `empty`, `folder`, `folders`, `found`, `gone`, `looked_for`, `may_be_disconnected`, `out_of_reach`, `places`, `state`, `unsure` |
| `library.moved_folder.forget` (new operation) | `move_id` (needed) | `forgotten` |
| `library.moved_folder.songs` (new operation) | `move_id` (needed), `after`, `limit`, `outcomes` | `new_path`, `next_after`, `old_path`, `outcome`, `proof`, `reason`, `record_id`, `songs`, `taken` |
| `library.moved_folder.status` (new operation) | `move_id` | `moves`, `taken_at`, `undone_at` |
| `library.moved_folder.takeover.execute` (new operation) | `confirmation_id` (needed), `move_id` (needed), `old_folder_is_gone` | `backup`, `elsewhere`, `left_out`, `left_out_songs`, `notes`, `path`, `reason`, `settings`, `state`, `taken`, `writer_busy` |
| `library.moved_folder.takeover.preview` (new operation) | `move_id` (needed), `old_folder_is_gone` | `all`, `alone`, `backup`, `blockers`, `can_take_over`, `confirmation_id`, `elsewhere`, `folder`, `free_bytes`, `left_out`, `made_already`, `notes`, `path`, `program`, `saved_folders`, `seconds`, `settings`, `size_bytes`, `songs`, `text`, `undos_lost` |
| `library.moved_folder.undo.execute` (new operation) | `confirmation_id` (needed), `move_id` (needed) | `backup`, `state`, `writer_busy` |
| `library.moved_folder.undo.preview` (new operation) | `move_id` (needed) | `backup`, `blockers`, `can_undo`, `changed_songs`, `confirmation_id`, `made_already`, `saved_folders`, `seconds`, `settings`, `songs` |
| `library.selection.summary` (new operation) | `excluded_ids`, `filter`, `ids` |  |
| `library.split_album.execute` (new operation) | `confirmation_id` (needed) | `completed_count`, `gone`, `items`, `message`, `moved`, `number`, `operation_id`, `original`, `path`, `split_run_id`, `state`, `stays`, `stopped`, `total` |
| `library.split_album.find` (new operation) | `folder` | `album`, `artist`, `gone_count`, `items`, `out_of_reach_count`, `path`, `ready_count`, `reason`, `refused_count`, `seconds`, `sheet`, `song_count`, `split_run_id`, `stopped`, `total`, `without_sheet_count` |
| `library.split_album.preview` (new operation) | `path` (needed), `album`, `encoding`, `folder`, `move_original`, `separate_intro`, `sheet`, `songs` | `album_artist`, `artist`, `chosen`, `confirmation_id`, `date`, `differences`, `encodings`, `file_name`, `free_bytes`, `gaps`, `genre`, `intro_seconds`, `key`, `left_behind`, `named_in_sheet`, `new_bytes`, `note`, `number`, `plex_playlist_songs`, `possible`, `reason`, `sheets`, `split_run_id`, `split_songs`, `sure`, `title` |
| `library.split_album.undo` (new operation) | `run_id` (needed) | `UNDONE`, `failed_count`, `items`, `message`, `path`, `split_run_id`, `state`, `still_in_recovery`, `stopped`, `total`, `undone_count`, `waiting_count` |
| `playlists.songs.add.execute` (new operation) | `confirmation_id` (needed) | `added`, `addition_id`, `playlist_id`, `status` |
| `playlists.songs.add.preview` (new operation) | `program` (needed), `device`, `folder`, `name`, `paths`, `playlist_id`, `run_id` | `already`, `confirmation_id`, `new`, `playlists`, `unknown`, `unknown_paths` |
| `playlists.songs.add.undo.execute` (new operation) | `confirmation_id` (needed) | `addition_id`, `gone_paths`, `moved_paths`, `status`, `taken_back` |
| `playlists.songs.add.undo.preview` (new operation) | `addition_id` (needed) | `confirmation_id`, `gone_paths`, `moved_paths`, `remove` |

## 0.9.12

No operation, argument or field is gone.

- **A playlist can go to JRiver:** `library.playlists.export.*` takes the `program` `jriver`. Such a
  copy has a `copy_name` and no `path`.
- **Copies in other programs can follow their playlist:** `library.playlists.copies.*` lists them,
  chooses which BeatNeat renews every night, and renews them now.
- **Hidden songs:** `audio.repair_files.*` takes the repair `hidden_songs`. It is never part of the
  default repairs: name it in `repairs`. Its Undo is `audio.lossless_repairs.undo`.
- **A song that holds up such a copy for more than 7 days** gives its playlist a row in the
  `recoveries` of `plex.playlists.carry.list`, with `waiting`, the number of songs.

| Operation | New arguments | New fields and values |
|---|---|---|
| `audio.repair_files.preview` |  | `changed_on`, `hidden_songs` |
| `library.convert_formats.preview` |  | `chapter_picture_bytes`, `chapters_note`, `unsupported` |
| `library.duplicates.audit` |  | `groups`, `matching_groups`, `matching_skipped`, `removable_groups` |
| `library.playlists.arrange.changes` |  | `copy_program`, `jriver` |
| `library.playlists.copies.list` (new operation) |  | `at`, `blocked`, `by_app`, `change_id`, `choices`, `code`, `copies`, `copy_id`, `current`, `device`, `end`, `every_night`, `failed`, `folder`, `help`, `jriver`, `kept`, `kodi`, `last`, `last_run`, `left`, `left_out`, `message`, `name`, `navidrome`, `next_at`, `open`, `path`, `playlist`, `playlist_name`, `program`, `reason`, `renewed`, `schedule`, `songs`, `start`, `status`, `unreadable`, `written`, `written_at` |
| `library.playlists.copies.renew` (new operation) | `copies` | `code`, `copy_id`, `counts`, `current`, `every_night`, `failed`, `kept`, `left`, `renewed`, `song_overdue`, `stopped`, `total`, `waiting_song` |
| `library.playlists.copies.set` (new operation) | `copy_id` (needed), `every_night` (needed) |  |
| `library.playlists.export.execute` |  | `copy_name` |
| `library.playlists.export.preview` |  | `copy_name`, `jriver`, `waiting_song` |
| `library.playlists.export.targets` |  | `jriver` |
| `library.sound.execute` |  | `notes` |
| `plex.playlists.carry.preview` |  | `closing`, `entries`, `waiting` |
| `plex.playlists.recipes.preview` |  | `half_double_tempo_matches` |
| `settings.get` |  | `default`, `kept_lists`, `partial` |

## 0.9.11

No operation, argument or field is gone. Two things can stop a call that worked before.

### What to know first

- **Breaking: a name that an operation doesn't know is refused.** Unknown arguments and fields, and
  values of the wrong kind, are refused on every way in, and nothing runs. Before, a wrong name was
  ignored, and the operation ran without it. The answer has the `error`, the `argument` and the
  `nearest` name that BeatNeat knows:
  - HTTP: status 422
  - MCP: a tool error with `status` 422
  - terminal: exit code 2
- **Breaking: a settings profile doesn't go back to 0.9.10.** `settings.profile.export` writes
  version `mp3-cleaner-settings-profile-v118`, and an older BeatNeat refuses it. Keep a profile
  that the older version wrote for a computer that still has that version.
- **Copies that the Sound workshop made stay.** `library.duplicates.remove.preview` leaves them alone
  and names their original in `own_copy_of`. Send `remove_own_copies` to remove them too.
- **`first_track` can be `null`.** In `library.mood.batch.writes` and
  `library.tempo_key.batch.writes`, a batch that was undone whole names no song.

### New: Playlists and the Sound workshop

- **Playlists:** `library.playlists.arrange.*` shuffles a playlist, spreads its artists and takes
  repeats out. `library.playlists.export.*` writes it as a file or for another program. Playlist
  files outside the folders that BeatNeat knows are `blocked`, with the reason `outside`.
- **Sound workshop:** `library.sound.check` measures and plans, `.preview` and `.execute` write, and
  `.undo` takes back.
- **Read a check page by page with `after`.** Send the `next_after` of the last page to
  `library.sound.rows`. An `offset` can skip a song when another one is written meanwhile.

### All names of 0.9.11

| Operation | New arguments | New fields and values |
|---|---|---|
| `library.duplicates.remove.execute` | `remove_own_copies` |  |
| `library.duplicates.remove.preview` | `remove_own_copies` | `duplicate_copies_sound_workshop`, `leave_alone`, `own_copy_of` |
| `library.playlists.arrange.changes` (new operation) | `limit` | `change_id`, `changed_at`, `changes`, `choices`, `closed`, `copy_name`, `done`, `message`, `name`, `open`, `playlist`, `state`, `undone` |
| `library.playlists.arrange.execute` (new operation) | `confirmation_ids` (needed) | `all_applied`, `applied`, `change_id`, `choices`, `entries`, `help`, `interrupted`, `kept`, `message`, `refused`, `status`, `stopped`, `undone` |
| `library.playlists.arrange.preview` (new operation) | `playlists` (needed), `include_order`, `keep`, `remove_repeats`, `seed`, `shuffle`, `spread`, `spread_by`, `strength` | `blocked`, `confirmation_id`, `copy_name`, `digest`, `first`, `last`, `pinned`, `playlist`, `ready`, `status`, `unchanged` |
| `library.playlists.arrange.resolve` (new operation) | `change_id` (needed), `choice` (needed) | `applied`, `choices`, `continue`, `entries`, `help`, `interrupted`, `keep`, `kept`, `message`, `put_back`, `refused`, `status`, `stopped`, `undone` |
| `library.playlists.arrange.undo` (new operation) | `change_id` (needed) | `applied`, `choices`, `entries`, `help`, `interrupted`, `kept`, `message`, `refused`, `status`, `stopped`, `undone` |
| `library.playlists.export.execute` (new operation) | `confirmation_id` (needed), `replace` | `applied`, `artist`, `change_id`, `entry`, `help`, `interrupted`, `left_out`, `message`, `path`, `place`, `reason`, `refused`, `status`, `stopped`, `title`, `written` |
| `library.playlists.export.preview` (new operation) | `playlist` (needed), `device`, `digest`, `folder`, `format`, `name`, `order`, `path`, `program` | `artist`, `blocked`, `confirmation_id`, `csv`, `entry`, `file`, `kodi`, `left_out`, `m3u`, `m3u8`, `message`, `navidrome`, `place`, `pls`, `ready`, `reason`, `replaces`, `status`, `title`, `titles_changed`, `unchanged`, `written`, `xspf` |
| `library.playlists.export.targets` (new operation) |  | `blocked`, `device`, `folder`, `formats`, `kodi`, `navidrome`, `program`, `targets` |
| `library.playlists.list` (new operation) |  | `blocked`, `change_id`, `code`, `copy`, `help`, `name`, `place`, `playlist`, `playlists`, `problems`, `program`, `reason`, `songs` |
| `library.playlists.read` (new operation) | `playlist` (needed), `limit`, `offset`, `spread_by` | `album`, `artist`, `blocked`, `change_id`, `code`, `copy`, `decade`, `digest`, `entries`, `genre`, `help`, `mood`, `outside_library`, `reason`, `song`, `songs`, `spacing`, `unknown` |
| `library.sound.check` (new operation) | `request` (needed), `readings_from` | `copy_count`, `estimate`, `gone_count`, `held_count`, `operation`, `out_of_reach_count`, `ready_count`, `refused_count`, `source_changed_count`, `stopped`, `unneeded_count`, `unreadable_count` |
| `library.sound.copies.update` (new operation) | `originals` | `away`, `changed`, `checked_count`, `counts`, `current`, `edited`, `failed`, `items`, `message`, `missing`, `operation_id`, `original`, `path`, `state`, `stays`, `stopped`, `unsure`, `updated` |
| `library.sound.execute` (new operation) | `confirmation_id` (needed), `playlist_exception_confirmation_id` | `COMMITTED`, `can_undo`, `counts`, `items`, `message`, `operation_id`, `path`, `state`, `stopped`, `target` |
| `library.sound.plan` (new operation) | `request` (needed) | `adds`, `blocked`, `by_album`, `chain`, `changes`, `channels`, `cut`, `estimate`, `folder`, `gone_count`, `keeps`, `limiter`, `loudness`, `mark`, `missing_steps`, `notice`, `out_of_reach_count`, `pass_on`, `place`, `potential_count`, `range`, `recipe_id`, `rumble`, `save`, `scope`, `steps`, `tone`, `too_many_channels_count`, `total`, `writer` |
| `library.sound.preview` (new operation) | `check_run_id` (needed), `chosen` | `all`, `change`, `confirmation_id`, `estimate`, `left_out`, `media_server_risks`, `media_server_warning`, `none`, `ready_count`, `recovery_capacity`, `some`, `undo` |
| `library.sound.recipes` (new operation) |  | `chain`, `changed_at`, `id`, `name`, `note`, `version` |
| `library.sound.recipes.delete` (new operation) | `recipe_id` (needed) | `deleted` |
| `library.sound.recipes.save` (new operation) | `recipe` (needed) | `chain`, `id`, `name`, `version` |
| `library.sound.rows` (new operation) | `check_run_id` (needed), `after`, `limit`, `offset`, `status` | `album_group`, `before`, `change`, `copy`, `gain_db`, `held`, `left_out`, `made_from_lossy`, `next_after`, `notes`, `path`, `ready`, `reason`, `refused`, `steps`, `target`, `unneeded` |
| `library.sound.undo` (new operation) | `operation_ids`, `run_id` | `FAILED`, `UNDONE`, `failed_count`, `items`, `message`, `state`, `stopped`, `total`, `undone_count` |
| `library.unreadable.list` |  | `only_changed_copy` |
| `library.unreadable.recycle.preview` |  | `only_changed_copy` |

## 0.9.10

No operation, argument or field is gone, and no operation of 0.9.9 needs a new argument. Some
answers mean something else now. Read these first.

### Quiet changes

These calls work as before and give no error, but their result differs.

- **An Undo can leave a playlist as it is.** Before, it refused as a whole when something else had
  changed a playlist file since. Now the songs come back, and the playlist gets back only the lines of
  this change. One that has none of them any more keeps its lines.
  Read `playlists_left` (`path`, `code`, `message`) and correct those playlists yourself. The code
  `playlist_placed` asks you to check the place of a song that came back. `playlist_own_lines` needs
  nothing: another program had saved the playlist, and the version before the Undo is in Activity.
  For `library.rename.undo`, `review.undo`, `review.bulk_undo`, `library.convert_formats.undo`,
  `library.convert_lossless.undo` and both duplicate restores.
- **Your own pick of an artist's spelling comes first.** Before, the preferred spellings came first.
  So the same track can get another spelling now: `respelled_artist` in
  `review.approve_all.preview` lists them. An approval with the former spelling is in `left_out`, or
  `review.apply.preview` and `.execute` refuse it, with `artist_pick_reapproval`. Call
  `review.approve` again for that track.
- **Changed files are in other groups.** `library.changed_files.results`, `.preview` and `.run`:
  - `saved_since` no longer holds `saved` (the sound was not compared). These files are in
    `sound_not_compared` and need one approval each.
  - `missing` moved from `could_not_read` to `needs_look`.
  - `use_filter` accepts only files with the result `tags`, also with `everything`.
  - Start again without a saved `after`, and preview again.
- **The backup comparison counts songs, not copies.** A song missing in two copies was 2 and is 1
  in `findings_total`, `rows_total` and `counts`. `copies` in each row names them.
  Only `clear` means that nothing is wrong.
- **A failed duplicate restore keeps what the kept copy got.** `library.duplicates.restore` took
  tags, ratings and plays back even so. Now they are `kept` until all their copies are back. Read
  `failed`, solve the cause and restore again.
- **A whole copy is held back, not removed.** The duplicate operations no longer choose a copy that
  is known to be damaged over a copy known to be whole. With the `detailed` quality model, the
  default, the same holds for a copy that nobody analysed. Such a group is in `not_removable` with
  `kept_copy_flawed` or `kept_copy_unmeasured`. Name the copy to keep, or run
  `library.audio_quality.analyze` first.
- **The integrity check takes more files.** Without arguments, `library.integrity_recheck.run` also
  checks files whose last scan ended with an error. For fewer files send `paths` or `folder`.
  `not_checked` names what was left out.
- **One run is one row in Activity.** In `history.activity`, count files with `count`, not rows.
  With `at_least` there are more. `history.activity.detail` has them all in `track_count`.
- **Two names of one artist share one pick.** When your preferred spellings name both,
  `library.artist_names.overrides.remove` takes the pick back whichever name you send.
  `identity_id` in the answer says which name had it.

### Other changes to handle

- **Review and covers:** above 256 songs, confirming a bulk Apply accepts the recovery limits
  listed by the preview. For tag history instead, pass `use_history: true` to both
  `review.apply.bulk_preview` and `review.apply.bulk_execute`. Approved covers still get
  verified copies. For cover-only batches, use `raise_limits` only after confirming the extra
  space and one `selection_id` for all parts of a selection.
- **Plex:** set `refresh_catalog: true` to force a fresh comparison. For missing paths, Plex
  preview can reuse a complete listing for 30 minutes when it can check for new songs.
  Both sync execute calls accept `leave_out` by path, including `album_merge` to keep a split.
  Cancellation can follow writes. Check `sync_rows`, `part_sent_paths` and `album_unconfirmed`
  before retrying. For playlist recovery, preview and execute the same single carry ID and
  `settle` choice. Choosing `restore` replaces the current playlist with the saved one.
- **Conversion Undo:** `new_file_missed` can mean two copies remain. A repeated format Undo
  returns `already_undone`, zero for `undone_count` and false for `complete`.
- **Kodi:** a possible rename blocks Clean. Scan in Kodi and preview again. For an album cover
  scan, `scan_status: requested` does not mean the scan finished.
- **Selections and paging:** pass `selected_paths` to preview a batch rename. In decode findings,
  `paths` filters the files but not the library-wide summary. Omit that summary with
  `include_summary: false`. Pass the repair journal's `next_before` as `before` for the next page.
- **Breaking: a settings profile doesn't go back to 0.9.9.** `settings.profile.export` writes
  version `mp3-cleaner-settings-profile-v117`, and an older BeatNeat refuses it. Keep a profile
  that 0.9.9 wrote for a computer that still has 0.9.9. BeatNeat 0.9.10 reads both.
- **`FAILED` doesn't say that the original is in place.** For `library.convert_formats.undo` and
  `library.leveling.undo`, show the `message`: it says where the original is, or that BeatNeat did
  not change it.
- **More repairs ask first.** `needs_choice` leaves the file out until its path is in the preview
  and in the execute call:
  - a FLAC that may already be damaged: `accept_possible_loss` in `audio.rebuild_flac` and
    `audio.repair_files`
  - an MP3 that may miss sound, or holds sound in a second format: `accept_uncertain_gaps` in
    `audio.repair_duration_header`
- **A plan says which files the last scan couldn't use.** `gone_count` counts the files that are no
  longer there, `out_of_reach_count` those whose drive or folder didn't answer. Look at both before
  you read "nothing found" as "all is right".
- **One file that left the Library no longer stops the others.** `audio.trim.preview` and
  `library.content_mismatch.rename.preview` give it the reason `not_in_library`.
- **An import holds for the settings it was shown with.** `settings.profile.apply_import` refuses its
  `confirmation_id` when the saved settings changed since. Preview it again.
- **A full recovery folder.** `library.tempo_key.batch.execute` doesn't start without room: make room
  and try again. When the folder fills up later, the run is `paused` with the `stop_reason`
  `fill_storage`. Make room, then continue the run instead of starting a new one.

### Also new

- **Mood, BPM and key:** written as one run with a `run_id` and one Undo. The `writes` operations
  list what an Undo can still take back. `library.mood.batch.measure` and
  `library.tempo_key.batch.measure` repeat the counts of their plan.
- **Mood words:** the pages say Feel now. The value stays `valence`, also in `review.mood.confirm`.
- **Conversion:** Continue on `library.convert_formats.execute` also goes on with an interrupted
  run, and converts only the files that are left.
- **Trimming:** a cancelled `audio.trim.preview` has `cancelled` and no `confirmation_id`. Its
  `items` can be incomplete.
- **Restoring removed files:** `library.recovery.restore.execute` answers `restore_run_id` and
  `undo` for the new Undo. `carry_unfinished` in the preview says that the kept copy may still have
  ratings or tags of the restored one.
- **Recent changes:** `history.recent_changes` reads at most 1,000 entries. A longer run has its
  whole count in `history.activity`.
- **Sounds** adds `notification_sounds` to `settings.get` and `settings.update`.
  Choose `attention` (default) or `never`. Windows notices and music playback keep their own settings.
  Saved values `warnings` and `off` load as `attention` and `never` respectively.
- **Deezer:** `deezer_enabled` in `settings.get` and `settings.update` (on by default), and
  `deezer` in `system.status`.

### All names

Mixed-cover plans now split large albums into batches rather than skipping them as
`too_many`. The duplicate audit still includes quality details; the shorter reference
description does not remove those fields.

| Operation | New arguments | New fields and values |
|---|---|---|
| `artwork.cover_only_batch.execute` | `raise_limits`, `selection_id` |  |
| `audio.lossless_repairs.journal` | `before` | `next_before` |
| `audio.rebuild_flac.execute` | `accept_possible_loss` |  |
| `audio.rebuild_flac.preview` | `accept_possible_loss` | `needs_choice` |
| `audio.repair_files.execute` (new operation) | `confirmation_id` (needed), `paths` (needed), `accept_possible_loss`, `repairs` | `failed`, `not_ready`, `not_started`, `operation_id`, `partly_repaired`, `repaired`, `stopped`, `undo`, `unfinished` |
| `audio.repair_files.preview` (new operation) | `paths` (needed), `accept_possible_loss`, `repairs` | `confirmation_id`, `duration_header`, `final_frames`, `flac_rebuild`, `messages`, `mp4_container`, `needs_choice`, `needs_choice_count`, `not_needed`, `plan`, `ready`, `reason`, `recovery_capacity`, `refused`, `repair_count`, `skipped`, `status` |
| `audio.repair_files.undo` (new operation) | `operation_ids` (needed) | `already_undone`, `failed`, `not_started`, `undo`, `undone` |
| `audio.trim.find` |  | `changed`, `gone_count`, `not_reached`, `out_of_reach_count`, `scan`, `unread` |
| `audio.trim.findings` |  | `gone_count`, `out_of_reach_count` |
| `audio.trim.preview` |  | `not_in_library` |
| `duplicates.groups.list` |  | `gone_count`, `out_of_reach_count` |
| `duplicates.restore` |  | `code`, `message`, `path`, `playlists_left`, `plex_rescan`, `plex_songs` |
| `history.activity` |  | `at_least`, `undo_count` |
| `history.activity.detail` |  | `track_count` |
| `library.albums.mixed_covers.plan` |  | `too_many` (retired skip reason) |
| `library.artist_names.audit` |  | `gone_count`, `out_of_reach_count`, `sources` |
| `library.artist_names.overrides.set` |  | `artist_name_preferred_spellings` |
| `library.backup_compare.audit` |  | `clear`, `removed_in_app` |
| `library.changed_files.preview` |  | `gone_count`, `out_of_reach_count` |
| `library.changed_files.results` |  | `decision`, `undo` |
| `library.changed_files.run` |  | `gone_count`, `out_of_reach_count`, `run_id`, `undo` |
| `library.changed_files.undo.execute` (new operation) | `confirmation_id` (needed), `decisions`, `run_id` | `refused`, `undone_count` |
| `library.changed_files.undo.preview` (new operation) | `decisions`, `run_id` | `confirmation_id`, `count`, `earlier_results`, `items`, `refused`, `undo` |
| `library.content_mismatch.rename.preview` |  | `not_in_library` |
| `library.convert_formats.plan` |  | `extensions`, `gone_count`, `out_of_reach_count` |
| `library.convert_formats.preview` |  | `already_count`, `audio`, `headroom_db`, `lossy`, `lossy_again`, `named_in`, `quality_loss`, `quality_note`, `reduced` |
| `library.convert_formats.undo` |  | `already_undone`, `code`, `complete`, `new_file`, `new_file_missed`, `new_file_note`, `path`, `playlists_left`, `undone_count` |
| `library.convert_lossless.undo` |  | `code`, `message`, `new_file_missed`, `new_file_note`, `path`, `playlists_left`, `restored_playlist_paths` |
| `library.decode_verify.findings` | `include_summary`, `paths` |  |
| `library.delete.execute` |  | `code`, `message`, `path`, `playlists_left` |
| `library.duplicates.audit` |  | `decided_against`, `duplicate_copies_repairable_defects`, `kept`, `out`, `ranking`, `removable`, `rounds`, `state`, `values` |
| `library.duplicates.restore` |  | `already_restored`, `failed`, `incomplete`, `message`, `playlist_own_lines`, `playlist_placed`, `playlists_left`, `plex_rescan`, `plex_songs`, `shown`, `status`, `unknown`, `waiting` |
| `library.genres.read` |  | `gone_count`, `out_of_reach_count` |
| `library.genres.repair.plan` |  | `gone_count`, `out_of_reach_count` |
| `library.integrity_recheck.run` | `checked_before`, `folder`, `which` | `all`, `already_checked`, `matching`, `missing`, `never_checked`, `not_checked`, `not_in_library`, `path`, `reason`, `unreadable` |
| `library.leveling.measure` |  | `gone_count`, `out_of_reach_count` |
| `library.leveling.plan` |  | `gone_count`, `notice`, `out_of_reach_count`, `potential_count`, `total` |
| `library.leveling.preview` | `chosen`, `method`, `missing_only`, `mode`, `target_lufs` | `change`, `left_out` |
| `library.missing_albums.report` |  | `gone_count`, `matched_files`, `out_of_reach_count`, `unmatched_files` |
| `library.mood.batch.execute` (new operation) | `confirmation_id` (needed) | `message`, `operation_id`, `run_id` |
| `library.mood.batch.plan` |  | `gone`, `gone_count`, `measured_already`, `not_in_library`, `not_measured`, `out_of_reach_count`, `path`, `potential_count`, `status`, `total`, `unavailable`, `unsupported_format` |
| `library.mood.batch.preview` (new operation) | `paths` (needed), `run_id` | `confirmation_id` |
| `library.mood.batch.undo` (new operation) | `operation_ids`, `run_id` | `already_undone`, `library_behind`, `restored` |
| `library.mood.batch.writes` (new operation) | `limit`, `run_id`, `standing` | `first_track`, `items`, `operation_id`, `path`, `standing_count`, `status`, `undone`, `undone_count`, `writes`, `written_at`, `written_count` |
| `library.mood.preview` |  | `valence` |
| `library.mood.readings` (new operation) | `after`, `group`, `include_counts`, `limit`, `run_id` | `confirmed`, `counts`, `items`, `left_open`, `mood`, `mood_review_low_confidence`, `mood_tag`, `next_after`, `not_measured`, `read`, `review_id`, `suggested`, `tagged`, `to_confirm`, `unavailable`, `unknown`, `unread`, `unsupported_format`, `valence`, `without_mood` |
| `library.musicbrainz_recheck.status` |  | `proposed_count`, `waiting_count` |
| `library.recovery.restore.execute` |  | `plex_songs` |
| `library.recovery.restore.preview` |  | `carry_unfinished`, `code`, `message`, `no_inventory_record`, `path`, `path_held_by_another_record`, `playlists_left`, `playlists_waiting`, `recovery_away` |
| `library.recovery.restore.undo.execute` (new operation) | `confirmation_id` (needed), `restore_run_id` (needed), `playlist_exception_confirmation_id`, `synchronize_plex` | `failed`, `gave_back`, `moved_to_recovery`, `operation_ids`, `plex_rescan`, `recovery_path`, `recovery_restore_plex_sync`, `refused`, `remaining_count`, `unfinished` |
| `library.recovery.restore.undo.preview` (new operation) | `restore_run_id`, `synchronize_plex` | `confirmation_id`, `gives_back`, `refused`, `since_restore`, `undoable` |
| `library.rename.batch.preview` | `selected_paths` |  |
| `library.rename.undo` |  | `code`, `message`, `path`, `playlists_left` |
| `library.rename.undo.preview` |  | `code`, `message`, `path`, `playlists_left`, `restored_playlist_paths` |
| `library.tempo_key.batch.execute` |  | `message`, `run_id` |
| `library.tempo_key.batch.plan` |  | `gone_count`, `out_of_reach_count`, `potential_count`, `total` |
| `library.tempo_key.batch.preview` | `existing`, `tags` | `bpm`, `initial_key`, `keep`, `replace`, `settings` |
| `library.tempo_key.batch.undo` (new operation) | `operation_ids`, `run_id` |  |
| `library.tempo_key.batch.writes` (new operation) | `limit`, `run_id`, `standing` |  |
| `media_servers.kodi.album_covers.scan` |  | `finished`, `requested`, `scan_status` |
| `media_servers.kodi.clean.preview` |  | `candidates`, `gone_count`, `renamed`, `renamed_count` |
| `plex.folder_sync.execute` | `leave_out` | `album_locations`, `album_unconfirmed` |
| `plex.folder_sync.preview` |  | `not_compared`, `not_found`, `not_reached` |
| `plex.playlists.carry.execute` | `settle` |  |
| `plex.playlists.carry.list` |  | `recoveries` |
| `plex.playlists.carry.preview` | `settle` | `leave`, `restore`, `undo` |
| `plex.playlists.recipes.list` |  | `recoveries` |
| `plex.playlists.recipes.save` |  | `valence` |
| `plex.sync.execute` | `leave_out` | `album_joins`, `album_locations`, `album_merge`, `album_splits`, `album_unconfirmed`, `attention_items`, `cancelled`, `part_sent_paths`, `release`, `sent_paths`, `songs_apart`, `source_paths`, `sync_rows`, `together`, `unconfirmed`, `unsent`, `unsent_paths`, `verified` |
| `plex.sync.preview` | `refresh_catalog` | `album`, `album_cover`, `album_joins`, `album_rating_key`, `path`, `plex_artist_changes` |
| `review.apply.bulk_execute` | `use_history` |  |
| `review.apply.bulk_preview` | `use_history` | `kept_bytes`, `kept_files`, `raise_limits`, `songs_fit`, `temporary_bytes` |
| `review.approve_all` |  | `artist_pick_reapproval`, `left_out`, `message`, `path`, `reason` |
| `review.approve_all.confirmed` |  | `artist_pick_reapproval`, `left_out`, `message`, `path`, `reason` |
| `review.approve_all.preview` |  | `own_edit_count`, `respelled_artist`, `respelled_artist_count` |
| `review.bulk_undo` |  | `playlists_left`, `restored_playlist_paths` |
| `review.queue.list` |  | `approval_warnings`, `undone_at` |
| `review.queue.page` |  | `approval_warnings`, `undone_at` |
| `review.undo` |  | `code`, `message`, `path`, `playlists_left`, `restored_playlist_paths` |
| `settings.get` |  | `notification_sounds` |
| `system.status` |  | `deezer`, `enabled`, `last_try_at`, `refused_tries`, `silent_since` |

## 0.9.9

**What to know first:**

- **Kodi's Clean needs the deleted folders confirmed.** When the preview names `gone_folders`, send
  exactly those names back as `deleted_folders`, after a person has confirmed that they were really
  deleted. Otherwise `media_servers.kodi.clean` answers `refused` with the `reason`
  `confirm_folders`. A program that sends only the `confirmation_id` still works when the preview
  names no such folder.
- **A check says what it did not check.** Look for `gone`, `not_found`, `not_checked`, `unread`,
  `left_out` and similar names before you read "nothing found" as "all is right". For the Library
  check-up, only `clear` means that.
- **Undo of a conversion or of Audio leveling can answer `FAILED`.** The write had stopped in the
  middle, and there is nothing left to undo. In 0.9.9 the original is then at its place. From 0.9.10
  on, the `message` says where it is.
- **A write can end with `recovery_required` or `recovery_paths`.** These files may have changed and
  could not be put back. Activity shows what to do.
- **An Undo can stay unfinished.** Artist names then gives the reason in `refusal` and the files in
  `files_not_undone`. JRiver playlists gives the playlists in `unfinished`. The next Undo goes on
  there.

| Operation | New arguments | New fields and values |
|---|---|---|
| `artwork.cover_only_batch.execute` |  | `plex_posters` |
| `audio.rebuild_flac.preview` |  | `damaged_audio_frames`, `not_needed`, `refused` |
| `history.activity` |  | `change_id`, `operation_id` |
| `library.albums.mixed_covers.execute` |  | `recovery_paths` |
| `library.artist_names.unify.execute` |  | `changed`, `kept_artist_changed`, `not_confirmed`, `outcome`, `playlist_changed`, `playlist_not_updated`, `playlists_updated` |
| `library.artist_names.unify.preview` |  | `playlist_changes`, `playlist_files_follow_changes`, `playlist_warning`, `plex_artist_merges_left_out`, `plex_artist_merges_planned` |
| `library.artist_names.unify.undo` |  | `chunks_not_undone`, `files_not_undone`, `partial`, `refusal` |
| `library.backup_compare.audit` |  | `listed`, `not_compared`, `problem`, `skipped`, `unread_path`, `unreadable` |
| `library.checkup.run` |  | `never`, `unread`, `unsolved` |
| `library.checkup.summary` |  | `clear` |
| `library.comment_frames.audit` |  | `changed_since_scan`, `gone`, `left_out` |
| `library.content_mismatch.audit` |  | `gone`, `not_checked` |
| `library.convert_formats.undo` |  | `FAILED`, `UNDONE`, `message`, `state` |
| `library.cover_facts.status` |  | `gone`, `not_found`, `scan_errors`, `tracks_unreadable` |
| `library.credits.audit` |  | `changed_since_scan`, `changed_since_write`, `gone`, `left_out` |
| `library.decode_verify.audit` |  | `gone`, `not_found` |
| `library.decode_verify.findings` |  | `gone`, `not_found`, `scan_errors` |
| `library.duplicates.audit` |  | `made_from`, `reach` |
| `library.folder_art.audit` |  | `covers_not_compared`, `error_count`, `errors`, `folders_not_scanned`, `left_open`, `reason`, `unread`, `unsolved` |
| `library.full_auto.execute` |  | `tag_version` |
| `library.full_auto.plan` |  | `song_artists_id3v24`, `tag_version_count`, `tag_version_note` |
| `library.full_auto.preview` |  | `song_artists_id3v24`, `tag_version_note` |
| `library.genres.repair.execute` |  | `recovery_required` |
| `library.leveling.undo` |  | `FAILED`, `UNDONE`, `message`, `state` |
| `library.missing_albums.report` |  | `undated` |
| `library.musicbrainz_recheck.status` |  | `gone_count`, `gone_since`, `unavailable_count`, `unavailable_due_count` |
| `library.release_ids.audit` |  | `changed_since_scan`, `gone`, `left_out` |
| `library.tags.release.preview` |  | `song_artists_id3v24`, `tag_version`, `tag_version_count`, `tag_version_note` |
| `library.tempo_key.batch.execute` |  | `recovery_required` |
| `media_servers.jriver.playlists.journal` |  | `confirmation_id`, `continue`, `cut_off`, `former_address`, `short`, `state`, `undo` |
| `media_servers.jriver.playlists.repair.execute` |  | `jriver_playlist_short`, `stop_reason` |
| `media_servers.jriver.playlists.repair.preview` |  | `removals_not_mapped`, `too_many_changes`, `unfinished_playlists`, `unreadable_playlists` |
| `media_servers.jriver.playlists.repair.undo` |  | `already_undone`, `unfinished` |
| `media_servers.kodi.album_covers.check` |  | `not_mapped`, `unread` |
| `media_servers.kodi.check` |  | `few_songs_on_disk` |
| `media_servers.kodi.clean` | `deleted_folders` | `confirm_folders`, `folder`, `gone_folders`, `reason`, `reasons`, `refused` |
| `media_servers.kodi.clean.preview` | `every_song` | `credential_rejected`, `folder`, `folders`, `gone_folders`, `listed`, `more`, `reason`, `small_folders`, `songs`, `stopped` |
| `media_servers.kodi.covers.preview` |  | `count`, `credential_rejected`, `folder_unread`, `limit`, `message`, `not_answering`, `not_checked`, `not_configured`, `not_mapped`, `reason`, `stopped`, `too_many_files`, `version_not_tested` |
| `media_servers.kodi.playlists.repair.preview` |  | `unlisted_problems`, `unread_playlists` |
| `media_servers.refresh.preview` |  | `in_other_folders`, `left_out` |
| `media_servers.waiting` |  | `unfinished_playlists` |
| `plex.album_duplicates.audit` |  | `albums_without_artist`, `artists_not_found` |
| `plex.artists.audit` |  | `partly_known_count` |
| `plex.playlists.recipes.list` | `recipe_id` |  |
| `plex.playlists.recipes.preview` |  | `new_random_order` |
| `plex.playlists.tags.read` |  | `gone`, `not_found`, `scan_errors`, `tried_before`, `unavailable` |
| `plex.various_artists_splits.audit` |  | `compilation_flags_unread` |
| `review.album.apply.preview` |  | `song_artists_id3v24`, `tag_version_count` |
| `review.apply.bulk_preview` |  | `song_artists_id3v24`, `tag_version_count`, `tag_version_note` |
| `review.apply.preview` |  | `song_artists_id3v24`, `tag_version_count`, `tag_version_note` |
| `review.rolled_back_approvals.preview` |  | `cannot`, `not_checked`, `outcome`, `settled` |

## 0.9.8

**What to know first:**

- **Rename of the whole library:** `library.rename.batch.items` no longer gives `shared_playlist`.
  Albums that share a playlist now move and are no longer held back with a warning.

| Operation | New arguments | New fields and values |
|---|---|---|
| `audio.replace_from_backup.preview` |  | `not_proven`, `shorter_copy` |
| `library.artist_names.alphabet_lookup.run` (new operation) | `confirmation_id` | `artists`, `cached`, `failed`, `looked_up`, `message`, `missing`, `names_in_your_alphabet`, `refresh`, `remaining`, `retired`, `without_name` |
| `library.artist_names.audit` |  | `alphabet`, `artist_id`, `artist_names_alphabet`, `language`, `message`, `musicbrainz_url`, `name`, `needs_lookup`, `original`, `status`, `without_name` |
| `library.rename.batch.items` |  | `shared_playlist` (**breaking:** gone) |
| `library.tags.album_details.execute` (new operation) | `confirmation_id` (needed), `navidrome_write_now` | `cover`, `operation_id`, `partly_written`, `status`, `tags`, `undo`, `undo_operation`, `undo_order` |
| `library.tags.album_details.preview` (new operation) | `source` (needed), `tracks` (needed), `fields`, `navidrome_write_now` | `album`, `album_artist`, `confirmation_id`, `cover`, `date`, `disc_number`, `disc_total`, `genre`, `inventory_id`, `path`, `publisher`, `skipped_fields`, `track_total`, `values` |
| `library.tags.release.preview` |  | `fill_missing_orchestra`, `fill_missing_soloists`, `orchestra`, `orchestra_counts`, `soloist_counts`, `soloists` |
| `library.tags.track_list.preview` (new operation) | `tracks` (needed), `album_fields`, `artist_first`, `entries`, `fields`, `matches`, `navidrome_write_now`, `text` | `album`, `album_artist`, `artist`, `date`, `disc`, `disc_number`, `disc_total`, `how`, `inventory_id`, `length_differs`, `length_seconds`, `line`, `number`, `pairs`, `path`, `skipped_lines`, `title`, `track_number`, `track_total`, `unpaired_lines`, `why_unpaired` |
| `review.album.apply.execute` |  | `orchestras`, `soloists` |
| `review.album.apply.preview` |  | `orchestras`, `soloists` |
| `review.apply.bulk_execute` |  | `orchestras`, `soloists` |
| `review.apply.bulk_preview` |  | `fill_missing_orchestra`, `fill_missing_soloists`, `orchestras`, `soloists` |
| `review.apply.execute` |  | `orchestras`, `soloists` |
| `review.apply.preview` |  | `fill_missing_orchestra`, `fill_missing_soloists`, `orchestras`, `soloists` |
