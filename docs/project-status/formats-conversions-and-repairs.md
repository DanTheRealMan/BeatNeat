# Formats, conversions and repairs

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Library and scanning](library-and-scanning.md) · Next: [Identification](identification.md)

| Capability | Current behavior |
|---|---|
| Format registry | One registry (`audio/formats.py`, `MediaFormat`) drives discovery, scan, Review, Apply/Undo/recovery, artwork, rename, duplicates, Full Auto and Plex. `system.media_formats` lists it. |
| Format conversion | `library.convert_formats.plan`, `.preview`, `.execute`, `.runs` and `.undo` support eight targets, four locations and verified recovery. [Format conversion](../user-guide/review-and-apply.md#format-conversion) |
| Audio leveling (0.8.45 candidate) | `library.leveling.plan`, `.measure`, `.preview`, `.execute` and `.undo` support playback tags, verified MP3 and AAC-LC frame gain and re-encoding. Measurement and Apply are separate runs. [Audio leveling](../user-guide/tools.md#audio-leveling) |
| BPM and key | Count and measure a selection, album, folder or Library in a resumable run. A decoder window needs at least 90% of requested samples and must meet the error limits. A failed or inconclusive field leaves the earlier estimate unconfirmed. Only new values can become tag suggestions under the saved field policies. Preview the checked tracks and apply them in one batch with a verified backup and Undo per file. [BPM and key](../user-guide/tools.md#tempo-and-initial-key-estimates) |
| WAV and SHN to FLAC preset | The existing `library.convert_lossless` operations and Full Auto retain their WAV and Shorten behavior; `wav_processing` = `tag_in_place` has Full Auto tag WAV files in place instead. |
| MP2 under an .mp3 name | `library.mp2_in_mp3.preview`, `.execute`, `.undo`, `.journal` convert MPEG Layer II to MP3 (`mp2_in_mp3_container` = `convert_to_mp3`) |
| Another format under a file's name | `library.content_mismatch.rename.preview`, `.execute`, `.undo` rename MP4/AAC (and FLAC, Ogg, WMA, APE) under an `.mp3` name to its content's extension in the same folder: filename-only transaction, Plex playlist and user-data carry, rescan (`content_mismatch_files` = `rename`); Tools > Audio files > Files named as another format. 0.8.62: audio-only `.webm` and `.mkv` files are proposed the `.mka` name Plex, Jellyfin, Emby and Navidrome add (kind `mka_name`, `matroska_rename_to_mka`, off by default); never a file with a video or subtitle track or unreadable tracks, never a taken name |
| RIFF-wrapped MP3 | `library.riff_wrapped_mp3.candidates`, `.preview`, `.execute`, `.undo`, `.journal` remux the MPEG frames byte for byte into a plain MP3 |
| MP3 stream repairs | `audio.repair_duration_header.preview` / `.execute` repair Xing/Info counts, stray bytes after ID3 and VBRI counts and seek entries. Manual confirmation also covers checksums, VBRI replacement, an unplayed broken first frame and zero bytes before or between intact frames. A gap and its header can be repaired together. A long TLEN blocks frame and gap removal. Header-only repairs keep that tag and show both durations. Uncertain gaps and VBRI replacements with a long tag require a per-file choice. The transaction verifies identical decoded PCM and keeps the original for `audio.lossless_repairs.undo`. |
| Find songs to trim | `audio.trim.find`, `.findings` and `.dismiss` find long silence, and the previous or next song on radio recordings, at the start and end of MP3, FLAC, WAV and AIFF files. They change no file. Another song is only ever "Check it yourself". Never runs by itself |
| Trim a song's start and end | `audio.trim.preview`, `.execute` and `.undo` cut silence or another song's audio off MP3, FLAC, WAV and AIFF files, exact to the sample. MP3 frames stay byte for byte. Each cut is proven by decoding both files; a stop in the middle is settled at the next start. Never automatic. [What a trim changes](../user-guide/tools.md#what-a-trim-changes-in-a-song) |
| Truncated final frame | `audio.repair_truncated_frames.preview` / `.execute` and `audio.repair.undo` trim a cut-short final MP3 frame (`truncated_frame_handling` = `repair`) |
| Damaged sources | `review.damaged_sources.list` lists damaged sources with their real container, lost audio, replacement copies and offered repairs |
| Unreadable files | A failed fingerprint records why the audio cannot be read (`drm_protected`, `audio_all_zero`, `not_audio`, `mostly_undecodable`, `damaged_frames`; migration 0090), shown in plain words; the v9 integrity audit reports the first four. `library.unreadable.list` lists them with their readable copies, the name/tag agreement and the backup check; `library.unreadable.recycle.preview` / `.execute` remove the ones with a confirmed readable copy recoverably, carrying Plex user data and playlist entries; Home > Library health > Show files |
| Older fingerprint failures | Each attempt records `FINGERPRINT_ENGINE_VERSION`; a failure an older version made is retried once (`fingerprint_retry_outdated_failures`): `library.fingerprint.missing` (`retry_outdated`), `library.identify`, `library.deep_research`, `library.process`, Home's Retry |
| Unsupported audio | `library.unsupported_audio.list` lists audio the scan found but cannot handle; a `zero_length` finding exists for every extension |

<details>
<summary>Formats, conversions and repairs: finer rules</summary>

- **Backends.** `flac_media`, `ogg_media`, `opus_media`, `ape_media`, `asf_media`, `aiff_media`,
  `wav_media`, `wavpack_media`, `musepack_media`, `dsf_media`, `dff_media` and `matroska_media`;
  MP3 and MP2 use the ID3 path. WAV writes the ID3 chunk and keeps the RIFF INFO list's title, artist, album, date,
  genre and track in step (`wav_riff_info_tags`); Full Auto converts WAV or tags it in place
  (`wav_processing`). DSDIFF writes an ID3 chunk, and DST-compressed DSDIFF is read only.
  Matroska and WebM audio (`.mka`, `.mkv`, `.webm`) are written by BeatNeat's own EBML
  writer (`ebml`, `matroska_layout`, `matroska_media`): album tags at level 50, track tags at
  30, FFmpeg's names too while `matroska_ffmpeg_names` is on, covers as `cover.jpg`/`cover.png`
  attachments (never in WebM), Void padding or a re-layout with the SeekHead and Cues
  recalculated; a file with a video track is read only. AAC and ALAC in M4A/audio-MP4 containers are native. An `.mp2` may hold MPEG Layer II or III
  (an `.mp3` requires Layer III); a cut-short final Layer III frame of an `.mp2` stays the
  repairable `truncated_final_frame`. `seed-uat --format mp3|flac|ogg|opus|ape|mp2|wma` builds a
  synthetic sandbox per format.
- **Audio digests.** Every non-MP3 write compares a tag-excluding audio digest before promotion:
  FLAC STREAMINFO and frames; Ogg every packet but the comment, with granules and page CRCs; APE
  from `MAC ` to the APEv2 tag (an ID3v1 trailer is set aside and re-appended); WMA stream/file
  properties and the Data Object. Tag aliases a file carries are kept in step. WebP covers are
  converted for every format except MP3. MP4 `cpil` is read as a bool; WMA (ASF) album frames are
  read and written. A FLAC with an ID3v2 tag before `fLaC` and an ID3v1 trailer passes the audit,
  and a tag write keeps both tags.
- **Lossless conversion.**
  - One ffmpeg decode feeds the encoder and the reference MD5. The staging FLAC is promoted under
    `<stem>.flac` only when its decoded MD5 and length and its STREAMINFO MD5, rate, channels, bit
    depth and sample count match; never over an existing file. 8-bit WAV becomes exact 16-bit FLAC.
  - Settings: `lossless_conversion_enabled` (on); `lossless_conversion_replace_originals` (on:
    originals move to `<backup>/lossless-conversion-recovery/` through Library Delete's verified
    managed recovery, never deleted); `flac_compression_level` (0-8, default 8); `ffmpeg_executable`
    (`ffmpeg`; conversion is disabled when ffmpeg or ffprobe is missing).
  - The preset shares Format conversion's tag and front cover mapping. It reads WAV ID3 and
    INFO and attached SHN tags. The preview names copied fields, omitted values and conflicts.
    Replacement conversions in both journals count as moves until Navidrome sees the new path.
    A new FLAC is registered by a Library scan of that file. Journal
    `lossless_conversion_events` with startup recovery; Undo is refused when the FLAC changed since.
    Conversions run one file at a time.
  - Full Auto converts its batch's WAV/SHN paths first (the preview binds
    `preview.lossless_conversion`) and reports `lossless_conversion`, `conversion_pending` and
    `conversion_followup_paths`; `library.process` lists WAV/SHN as `conversion_pending` instead of
    failing.
- **MP2 to MP3.** The Layer II audio is decoded and encoded as MP3 at `mp2_conversion_bitrate` (CBR
  320 by default, never below the source's bit rate); tags and cover are copied and the result
  verified; the original stays in managed recovery (journaled, undoable). The alternative choice
  renames the file to `.mp2`.
- **RIFF-wrapped MP3.** The repair copies the MPEG frames byte for byte into a plain MP3 with the
  tags, verifies it, keeps the original in managed recovery and journals it
  (`riff_mp3_repair_events`). Candidates come from the damaged sources;
  `review.damaged_sources.list` offers the repair (`riff_wrapped_mp3_repair` = `offer`); a
  RIFF-wrapped file whose audit found no failure is previewed by path.
- **Truncated final frame** (`truncated_frame_handling`, Settings > Backups and recovery).
  - `repair` (default): verified backup, trims only the partial frame (about 26 ms, hard cap 8,192
    bytes), keeps an APEv2/ID3v1 trailer, re-audits and records a receipt in
    `audio_repair_receipts` with the trimmed bytes and their offset (0.8.37, migration 0100).
    `write_as_is` writes only when the truncated frame is the sole failure; `skip` leaves the file.
  - Library > Repair Frames handles 1-256 rows; `audio.repair.undo` rebuilds the original from the
    receipt's trimmed bytes under every backup strategy (`restored_from` `trimmed_bytes`), or from
    the kept full-file backup of a repair made before 0.8.37.
  - In Full Auto the gate is read-only; the trim runs immediately before the file's single write and
    binds that write to the repaired bytes (`truncated_frame_repair_operation_id`). A failed trim is
    Source Recovery Required; `library.source_recovery.review` is read-only. Write a cover
    (`artwork.cover_only`) previews the trim, makes it inside the artwork staging copy, and
    reports it in `source_repairs`. One backup and `artwork.undo` cover both changes.
  - A repair moves identification runs bound to the prior snapshot to the repaired size and
    modification time in the same transaction; its Undo moves them back.
- **Damaged sources.** They report their real container (`damaged_source_container`) and lost audio
  (`lost_audio`); replacement copies are searched (see `needs_good_copy` under [the write
  path](the-write-path-and-recovery.md)).

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Library and scanning](library-and-scanning.md) · Next: [Identification](identification.md)
