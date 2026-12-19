# Library audits

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)

| Capability | Current behavior |
|---|---|
| Library check-up | `library.checkup.run` counts saved fingerprint groups, integrity findings, missing genres and missing cover facts. It reuses unchanged ID ranges and resumes between checks. `library.checkup.summary` exposes the saved findings shown in Tools and Home. Audio measurement is explicit. |
| Integrity audit | `library.integrity_audit` runs bounded, source-snapshot-bound structural audits per container; results are sortable, filterable, color-independent and never write or upload media |
| Damaged sources | One rule classifies a source as damaged, repairable or healthy; Library shows Damaged (manual review) and Repairable (truncated final frame) |
| Credits | `library.credits.audit` and `library.credits.repair.preview` / `.execute` / `.undo` restore credits earlier writes lost |
| Release ids | `library.release_ids.audit` and `library.release_ids.repair.*` fix stale MusicBrainz ids |
| Comment frames | `library.comment_frames.audit` and `.repair.*` remove ID3v1 comments earlier writes copied |
| Content classes | `library.content_classes.audit` and `.groupings` classify and group non-music content |
| Speech | Optional local speech recognition (`content_speech_recognition`, `library.content_speech.status`) |
| Contradictions | `library.approved_contradictions.audit` and `.rewrite.*` find approved copies a later decision contradicts |
| Other read-only audits | `library.track_totals.audit`, `library.title_repeats.audit`, `library.approved_placeholders.audit`, `library.content_mismatch.audit`, `library.stale_frames.audit`, `library.unsupported_audio.list`, `library.coverage.audit` |
| Cohort analysis | Read-only cohort analysis of album artist, track/disc totals, date, genre, conflicts and duplicate positions |
| Album completeness | `library.albums.completeness.audit` compares chosen editions with cached MusicBrainz tracklists and reports missing tracks and discs, extra tracks and split folders. Albums shows Incomplete, a matched-position column and CSV details. |
| Missing albums | `library.missing_albums.report` lists the release groups MusicBrainz knows for an artist that the Library lacks, by release type, owned by matched release group or by normalized title; filters for types, years and official releases; paged with Pause, Continue and Cancel; a CSV export only of a whole run. Tools > Missing albums, from a track or an album in Library. |

<details>
<summary>Library audits: finer rules</summary>

- **MP3 structure.**
  - A validated ID3v2.2/2.3/2.4 header (and matching v2.4 footer) boundary leads to a bounded
    audio-start sample; tag bytes cannot confirm either audio window; structural reads stay within
    1 MiB + 256 KiB + 20 bytes besides parser I/O; ID3 bounds, MPEG frame continuity, parser and
    technical facts and fingerprint-duration consistency combine.
  - Short reads, malformed header or footer boundaries and source changes fail closed; the exact
    source identity is checked on the opened handle, after sampling and after parser inspection
    (same-size/mtime replacements are rejected).
  - Strict bounded APEv2 trailer recognition (exact bounds, optional header/footer agreement, item
    sizes, keys and UTF-8, optional trailing ID3v1, no audio overlap) removes no bytes; malformed,
    oversized or overlapping tags, unknown gaps and truncated audio stay held; a tag's binary
    payload never supplies missing frame bytes.
  - `low_bitrate` uses the average of the frames after a bogus first frame when the Attention
    finding `leading_frame_bitrate_mismatch` (first frame without a Xing/Info/VBRI header against
    the average after it, over 15 % and 10 s) is present; a `fingerprint_duration_mismatch` those
    frames explain becomes Attention instead of Fail.
- **Other containers** (nothing decoded). FLAC metadata chain, first-frame CRC-8, final-frame CRC-16
  and sample total; Ogg page CRCs, codec headers and last page for `.ogg` Vorbis and `.opus` Opus;
  APE descriptor, header, seek table
  and data length; WMA header objects and Data Object extent; lossless and multichannel formats
  accept 88.2-192 kHz and up to eight channels. The MP4/M4A audit walks box headers only: a
  truncated container's `mp4_structure_invalid` summary gives declared and present bytes; a video
  track is the Attention finding `mp4_contains_video`. Ogg Opus, Ogg FLAC, Speex or Theora in an
  `.ogg` are `ogg_unsupported_codec` (Fail) and never written; a DRM-protected WMA is Attention
  (`asf_drm_protected`).
- **Audit versions.** An audit-version change invalidates older evidence for reuse; old findings are
  re-audited, never relabeled or cleared in bulk; Full Auto and processing re-audit older versions;
  old Attention is re-audited before trusted-local Plex work; unreadable sources keep their recovery
  quarantine. `bitrate_missing` stays a Fail finding meaning neither header nor audio gives a rate.
- **Damaged-source rule** (`domain/source_damage.py`, SQL `damaged_source_expression`). Damaged when
  the audit fails with a Fail finding other than `truncated_final_frame` and the audit-incomplete
  codes (`stale_inventory`, `changed_during_audit`, `unavailable`, `indirect_path`, `not_regular`);
  repairable when the truncated frame is the only Fail; Attention notes (very short files included)
  never make a source damaged. `library.inventory.list` (`pipeline`), `.get` and `review.queue.list`
  (`damaged_only`) carry `integrity_class`, `damaged_source`, `damage_summary` and
  `damage_findings`; Full Auto's classification adds `damaged_source` and `damage_summary`. Re-audit
  damaged sources through the Damaged source filter and Audit Selected.
- **Credits.**
  - Lineage across writes (cover writes included) with evidence from the oldest write (journaled
    tags, a retained backup or a byte-identical copy found through a 256 KB audio window and then
    SHA-256) finds dropped roles, collapsed producers, composer and label losses and "/"-joined ID3
    frames.
  - Statuses `lost`, `ok`, `unverifiable` (`probable_collapse` notes a joined credit),
    `changed_since_write`, `unreadable`; audit version `credits-audit-v2`.
  - The repair writes exactly the plan through the metadata transaction (one transaction-only
    `credits` decision per file); it restores joined genres (`genre_values_refusal`: 2-64 plain
    names round-tripping in v2.3 and v2.4, non-blank, at most 1,024 characters, no "(17)"
    references; the first becomes the managed genre; `credits_restore_genres`, on), joined frames
    up to 32,768 characters per value and 65,536 per frame, and an emptied ID3v1 comment
    (`id3v1_comment_refusal`: 1-30 Latin-1 characters; never adds a trailer,
    `id3v1_trailer_missing`; `credits_restore_id3v1_comment`, on).
  - Not-repaired codes (`genre_values_not_writable`, `genre_values_translated`,
    `genre_values_not_representable`, `id3v1_comment_not_writable`, `id3v1_trailer_missing`) carry
    `not_repaired_reasons`; the summary adds `genres_restored` and `id3v1_comments_restored`.
  - Library > More > Credits audits by status (Load More), filters by folder, shows evidence and
    planned changes, previews a repair of up to 256 files, confirms with refusals by reason,
    reports per-file results and undoes the last repair.
- **Release ids.** The audit reports `set_release` (with `release_group_conflict`), `remove_stale`,
  `unverified` and `conflict_groups`, paged or as a JSON Lines report. The repair (1-256 files)
  changes only MusicBrainz ids with a confirmation, `include_unverified`, one transaction-only
  `release-ids` decision per file and isolation; `check_plex_albums` (default on) lists
  `plex_album_groups.mergeable_group_ids` by reading up to three files per Plex album container.
  Library > More > Release IDs offers the same.
- **Comment frames.** `copied` only when pre-write evidence lacks the frame, the writes link byte
  for byte, the file is the last write's output and the frame is exactly the evidence trailer's
  comment; otherwise `already_present`, `unproven` (`no_evidence`, `ambiguous_evidence`,
  `different_comment`, `not_a_copied_comment`) or `changed_since_write`. The repair removes exactly
  a proven copied frame (`ManagedID3Values.remove_copied_v1_comment`, refusal
  `copied_id3v1_comment_frame`) only while the trailer holds the same comment; with
  `comment_frames_restore_trailer` (on) an emptied trailer comment is written back first; journaled
  tags of the merge era prove absence only. Library > More > Comment frames.
- **Non-music content.** `library.content_classes.audit` classifies clips, sound bites, radio bits,
  commercials, promos, TV themes, test signals, sound effects, personal recordings, spoken word or
  music from names, tags, durations, release types and decoded audio;
  `library.content_classes.groupings` returns the values rows (see the content rules under
  [settings](settings-and-rules.md)).
- **Speech recognition** is an optional add-on: the `speech` extra
  (`uv sync --frozen --extra speech`), `content_speech_recognition` (`off` / `local_whisper`) and
  `library.content_speech.status`, with machine-local device, compute type, threads and
  model-download policy. Setup reports model bytes and an ETA while fetching Whisper. Stopping
  setup discards that unfinished download and preserves cached models. Recognition runs locally.
- **Contradictions.** The audit reads MusicBrainz's stored release facts (roles by release-group
  type and the original edition's tracklist, plausible group dates without promo dates, no year
  truncation, authoritative titles only) and needs a direct aligned fingerprint match per pair;
  spellings resolve by the name authority and release title (`approved_contradictions_spelling` =
  `authority`); Various Artists originals count only when proven
  (`approved_contradictions_va_authority` = `proven_original`). Approved contradictions
  (`approved_copy_contradictions` = `rewrite_follow_up`) are found read-only by recording id or
  matching fingerprint and rewritten through `review.approve_values` and `review.apply` (Undo per
  file) after confirmation. A compilation copy never decides, an artist-album copy is never proposed
  onto a compilation, the first artist album wins, undecidable conflicts are `needs_review` with
  `candidates`, spellings resolve to the Library's majority, and `decided_by_path` names the
  deciding file.
- **Cohort analysis.** Bounded and read-only; Review > More offers it.

</details>

## Full-decode verification (0.8.37)

- `library.decode_verify.check`, `.audit` and `.findings`: every file decoded from its first frame
  to its last (decoder errors and errors a minute, a FLAC's MD5 against its samples, dropouts,
  digital-silence runs, the decoded length against the header), judged by
  `decode_verify_sensitivity` (`standard`).
- Results kept by file identity (`decode_verifications`, migration 0101). A repeat check
  takes new and changed files and [files due for another measurement](../business-logic/full-decode-verification.md#which-files-are-checked-again).
  These include Verified WavPack, Matroska and WebM files whose headers the earlier reader
  could not read. `not_verified_since` takes older results too.
- An operation run in the shared worker pool (`decode_verify_workers` = 8,
  `decode_verify_share_pause_ms` = 0, both machine-local) with Pause, Continue and Cancel.
- Findings feed Review > Damaged sources, Approve All and Full Auto (`decode_verify_damaged_files` =
  `hold`), Home's health, Analytics and the Unreadable files list; Replace from backup takes a
  matching copy of a FLAC with an MD5 mismatch.
- Tools and Home open the three-step Full decode check. A read-only desktop uses the verified
  local automation writer for findings, Verify and the controls on that saved run.

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)
