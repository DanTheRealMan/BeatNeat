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
  middle, and the original is at its place. There is nothing left to undo.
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
