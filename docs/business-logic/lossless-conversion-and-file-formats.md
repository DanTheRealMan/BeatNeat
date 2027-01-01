<a id="lossless-conversion"></a>
# Lossless conversion and file formats

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Duplicate copies](duplicate-copies.md) · Next: [Plex synchronization](plex-synchronization.md)

The Library reads common compressed and lossless formats. [Format conversion](../user-guide/review-and-apply.md#format-conversion)
writes verified copies in eight target formats. The separate WAV and SHN preset still makes an
exact FLAC copy for Full Auto and existing automation clients.

| Format | How BeatNeat treats it |
|---|---|
| MP3, MP2 | Inventoried, researched and written (tags and covers; the [single rewrite](safety-gates.md#the-single-rewrite) for MP3); the [MPEG audit](safety-gates.md#integrity-audit-and-truncated-frames) checks their frames, and a truncated final MP3 frame is repairable |
| MP4/M4A, FLAC, Ogg Vorbis, APE, WMA | Inventoried, researched and written, each in its own tag keys; each has its own structure audit ([MP4](safety-gates.md#integrity-audit-and-truncated-frames), [the others](safety-gates.md#audit-formats)) |
| WAV, SHN | Integer PCM WAV is read and tagged in place by the tag editor, the spreadsheet import and Write a cover (an ID3 chunk, with the RIFF INFO list kept in step under [`wav_riff_info_tags`](settings/audio.md#setting-wav-riff-info-tags)). Full Auto and `library.process` convert WAV first, or research and tag it in place, as [`wav_processing`](settings/audio.md#setting-wav-processing) says. Shorten is always a conversion source. Both use the FLAC preset below. |
| Matroska, WebM | Matroska audio (`.mka`, audio-only `.mkv`) and WebM audio (`.webm`) are inventoried, researched and written by BeatNeat's own Matroska writer: album tags at level 50, track tags at level 30, and the names FFmpeg-based players read while [`matroska_ffmpeg_names`](settings/audio.md#setting-matroska-ffmpeg-names) is on; the cover is a `cover.jpg`/`cover.png` attachment, never in WebM. A file with a video track is read only. See [what Matroska and WebM can hold](../user-guide/scanning-and-the-library.md#matroska-and-webm) |
| Lossless or lossy | For duplicates, FLAC, WAV, AIFF, APE, ALAC and WMA Lossless are lossless and every other format is lossy; a Matroska or WebM file is lossless when its main audio track is FLAC, ALAC or PCM ([format classes](duplicate-copies.md#duplicate-format-classes-0785)) |

By default WAV and SHN files are converted losslessly to FLAC, and the originals are replaced: they
move to the recovery folder. Both are settings.
`application/lossless_conversion.py` converts them, one journaled transaction per file
(`lossless_conversion_events`, migration `0058_lossless_conversion_events`, append-only with a
transition trigger):

```mermaid
flowchart LR
    P["Preview<br/>(1-256 files)"] -->|confirmation_id| S["STARTED<br/>source = previewed size/mtime,<br/>FLAC name free"]
    S --> E["ffmpeg: decode once,<br/>encode hidden staging FLAC,<br/>stream source PCM (MD5)"]
    E -->|decode error| D["FAILED damaged_source<br/>original unchanged"]
    E --> V{"FLAC PCM MD5 + length,<br/>STREAMINFO MD5, rate,<br/>channels, bits, samples,<br/>tags, source unchanged"}
    V -->|any mismatch| X["FAILED verification_failed<br/>staging removed"]
    V -->|all equal| R["VERIFIED → rename without<br/>replacing → SHA-256 → PROMOTED<br/>→ Library scan hook"]
    R --> O{"lossless_conversion_<br/>replace_originals"}
    O -->|on| M["ORIGINAL_RECOVERY_INTENT →<br/>verified copy to recovery →<br/>source removed → ORIGINAL_RECOVERED"]
    O -->|off| K["original stays"]
    M --> C["COMPLETED (Undo)"]
    K --> C
```

| Rule | Behaviour | Setting |
|---|---|---|
| What converts | `.wav` and `.wave` (while `wav_processing` is *Convert to FLAC first*) / `.shn` (any case), not hidden; integer PCM of 16 or 24 bits and Shorten's 16-bit samples. Float, 8-bit and 32-bit PCM and compressed audio in a RIFF container are `unsupported` and left as they are; an empty or undecodable file is `damaged` | [`lossless_conversion_enabled`](settings/audio.md#setting-lossless-conversion-enabled) (default on; off leaves every WAV/SHN as it is) |
| Where the FLAC goes | Same folder, same stem, `.flac` (lower case). A taken name is a `collision` (reported like a write's `filename_collision`, with `audio_identical` from the decoded samples at execution); nothing is overwritten and no numbered name is invented. Two selected sources with one target: the second is a collision | — |
| Verification | One ffmpeg process decodes the source once, feeds the FLAC encoder (`-compression_level`, bit-exact muxing, no tags) and streams the decoded PCM, whose MD5 is the reference. The staged FLAC must decode to the same MD5 and byte length, and its STREAMINFO must carry the same MD5, sample rate, channels, bit depth and samples per channel; the mapped tags must be present and the source unchanged (size, mtime) | [`flac_compression_level`](settings/audio.md#setting-flac-compression-level) (0-8, default 8), [`ffmpeg_executable`](settings/audio.md#setting-ffmpeg-executable) |
| Tags | Both conversion paths use the same mapper. WAV ID3 wins over a different INFO value and the preview shows both. INFO fills missing title, artist, album, genre, date, track and comment (`ICMT`). Attached SHN APEv2 or ID3 tags, multiple artists and the front cover can carry over. The preview names invalid dates and track numbers with their text. The preset records up to 32 INFO fields of 512 characters each and checks the staged FLAC's tags and audio before promotion. | — |
| Sidecars | `.txt` `.md5` `.ffp` `.st5` `.sfv` `.log` `.cue` `.nfo` `.m3u` `.m3u8` in the folder are listed and never touched (an `.md5` names the old bytes) | — |
| Originals | Moved to `<backup_directory>/lossless-conversion-recovery/<id>/<name>` through the managed recovery of `library.delete` (verified copy, then the source is removed); never deleted, local or network. A move that is refused keeps the original next to the FLAC. Replacing needs a recovery folder (the preview refuses otherwise) and is checked against the recovery capacity limits | [`lossless_conversion_replace_originals`](settings/audio.md#setting-lossless-conversion-replace-originals) (default on), `backup_directory`, `recovery_limit_mode` |
| Library | The FLAC is handed to one registration hook, a Library scan of that one file (`library.scan` `selected_files`), which inventories it with its tags; Undo marks its row unavailable | — |
| Undo | `library.convert_lossless.undo`: refused when the FLAC's SHA-256 changed, when a drive doesn't answer, or when the original is neither at its path nor in recovery (0.9.9: the FLAC is then the only file of the song); restores the original (verified copy, never over an existing file; its recovery copy is then released) and moves the FLAC to recovery (its Library row becomes unavailable) | `backup_directory` |
| Crash recovery | Startup (desktop, API, MCP): before promotion the staged copy is removed (`FAILED interrupted`) unless the verified FLAC already holds its name (`PROMOTED`, `COMPLETED`); after promotion the operation completes, finding a moved original in the folder with the conversion's id, else by name, size and time and by its recorded checksum (0.9.9: when more than one file fits, none is taken and all are named); an interrupted Undo becomes `UNDO_FAILED` (run Undo again). While a drive doesn't answer, nothing is recorded (0.9.9: also when it goes away during the check) | — |
| Full Auto, process | Full Auto converts WAV/SHN paths of its batch first (its preview binds the conversion's `confirmation_id`); new FLAC files are processed by a following run (`conversion_followup_paths`). `library.process` never converts and lists them as `conversion_pending`; so does Full Auto when the conversion is off or ffmpeg is missing | `lossless_conversion_enabled` |

**Sizes and speed** (measured on 16-bit 44.1 kHz stereo files; ffmpeg read the files on a share and
wrote only to a local scratch folder; every non-empty file converted losslessly with every check
equal, and zero-byte files were reported damaged). At level 8 a WAV's FLAC is 24-62 % of it
(median 48 %, 50 % of the bytes overall), an SHN's 88-97 % (median 91 %; Shorten already
compresses). Level 5 was 0.2-5.5 % larger on WAV (median 2.8 %) and 0.1-1 % on SHN, and level 8
about 18 % slower. Decode and encode ran at 67 MB/s of WAV and 37 MB/s of SHN, the FLAC decode check
at 190-250 MB/s: about 0.6 s per median WAV (31 MB) and 2 s per median SHN (71 MB) before the share
writes and the move to recovery.

<a id="production-fixes-0790b"></a>

## What goes along into another file

Format conversion and the Sound workshop use the same rules (0.9.11).

| Part of the song | In another format | In the same format |
|---|---|---|
| Tags with a field of their own in both formats | go along, also several values of one field | every tag goes along |
| Tags the new format has no field for | stay behind; the preview names them | go along |
| Front cover | goes along; other pictures only within one format | every picture |
| Chapters | go along, except into WAV and AIFF; the preview says how many get lost | go along |
| Timed lyrics of a song that is cut | stay behind, because their times would be wrong | the same |
| Loudness tags | go along only while the sound is the same; else they are measured again | the same |
| Rating and play count | go along | go along |

**Cue sheets.** A `.cue` file goes along when every song it names does, into one folder and with the
same length. The copy names the new files; everything else in it stays byte for byte. In any other
case it stays with its songs, and the plan says why. It is written with the last of its songs, and
the Undo of that song takes it back.

**The note about the sound.** A file whose sound was changed carries a tag that says so
(`BEATNEAT_SOUND`). It can lower what the file counts as in Duplicates, never raise it.

### Chapter marks

A chapter mark is a place in a long song or a book to which a player can jump (0.9.12). It has a
start, and it can have an end, a name, a picture and a link.

| Format | Where BeatNeat reads and writes them | What it can't hold |
|---|---|---|
| MP3 | `CHAP` and `CTOC` frames | |
| M4A (AAC, ALAC) | the chapter track of iTunes and QuickTime, and the short list (`chpl`) for other players | links; pictures of both kinds, JPEG and PNG, in one file; a pictured chapter before one without |
| FLAC, Ogg Vorbis, Opus | `CHAPTER001` comments | pictures; an end that isn't the start of the next one |
| WAV, AIFF | | chapters |

1. The preview names what the new format can't hold, such as **Chapter pictures**, or says *The 14
   chapter marks can't be kept in this format.*
2. BeatNeat reads the marks back from the finished file before it takes its place. When one differs,
   nothing is written.
3. **Cut silence** moves the marks with the music. A chapter that reaches into the silence begins or
   ends at the cut. One that lies whole in it goes. The preview and the result say how many. A first
   chapter that began with the song, and a last one that ended with it, still do and aren't counted.
4. When the marks of a song can't be read, it isn't cut. Saved in another format, it says that they
   stay behind.
5. Undo brings the original back byte for byte, with its marks.

The size in the Sound workshop includes the chapter pictures left after a cut. M4A stores identical
pictures once. MP3 stores a copy for each chapter. From 5 MB of extra copies, both previews say
how much space those copies take. If the pictures won't fit in the MP3 tag or the chapter times
won't fit in an M4A file, the song stays unticked and the preview says why.

In an M4A file the names and the pictures of the chapters lie in a part of their own behind the
sound. BeatNeat's check that the sound is the same leaves that part out.

## Copies follow the corrections of their original

A copy from the Sound workshop that was made beside its original follows it (0.9.11).

1. BeatNeat compares the original's size and time with what they were when the copy was last written.
2. When they differ, the copy gets the tags, the cover and the chapters its original has now. An Undo
   on the original counts as well.
3. The copy keeps its own sound, its loudness tags, the note about its sound and its encoder's notes.
4. Each update has a backup and its own Undo. An update that a person took back isn't made again until
   the original changes once more.

BeatNeat looks for such copies when a job that changed files has ended, and every quarter of an hour.

These copies are listed and never written:

- one that a person edited in BeatNeat, or that another program changed;
- one whose drive doesn't answer;
- one whose original was changed by another program, unless the fingerprints show the same recording.

A copy that isn't there any more is only counted. A copy that a person removed isn't made again by a
saved recipe. Undo doesn't count as removing. While its drive doesn't answer, BeatNeat waits.

## What a copy needs in the recovery folder

Nothing, because its original stays where it is (0.9.11). BeatNeat checks the original before it
reads it, again when the new file is ready, and once more before the new file gets its name. When
the original changed in between, no copy is made. Undo moves the copy into the recovery folder and
leaves the original alone. It is refused when the original is gone, because the copy may then be the
last version of the song.

## Files whose content is another format than their extension

A file's extension can name another format than its bytes hold. BeatNeat reads such a file by
what it really is, never writes it as the wrong format, and converts or remuxes it where that is
lossless or explicitly chosen.

| Content under the name | What happens | Setting |
|---|---|---|
| MP4/AAC under an `.mp3` name | The scan reads the file with its real container's reader; the integrity audit audits it as that container and reports `extension_content_mismatch` (attention, never damage); every writer refuses it with the rename to the extension its content needs (`.m4a`). `library.content_mismatch.audit` lists every such file | **fixed** |
| MPEG Layer II under an `.mp3` name | `convert_to_mp3` (default) decodes the file and encodes a real MPEG-1 Layer III MP3 at `mp2_conversion_bitrate` (CBR 320 kbps by default: never below the source's bitrate; `match_source`, `vbr_v0`), copies the tags and the cover, verifies the length (50 ms) and the decoding, keeps the original in the recovery folder (journaled, undoable) and renames the file to `.mp2` when it cannot be converted; `rename_to_mp2` only renames; `report` lists. The file can then take its decided tags. `library.mp2_in_mp3.preview` shows what the setting does for 1-256 files | [`mp2_in_mp3_container`](settings/audio.md#setting-mp2-in-mp3-container), [`mp2_conversion_bitrate`](settings/audio.md#setting-mp2-conversion-bitrate) |
| MPEG audio in a RIFF/WAVE container under an `.mp3` name | Such a file can carry an ID3 tag before its RIFF header: ffmpeg refuses it ("invalid start code ID3 in RIFF header"), Mutagen reads an MP3 stream, Full Auto holds it `source_recovery_required`, and backups often hold the same bytes. Under `offer` (default), `review.damaged_sources.list` (`repair`) and `library.riff_wrapped_mp3.candidates` offer the lossless remux (`library.riff_wrapped_mp3.preview`, `.execute`, `.undo`): the MPEG frames copied byte for byte into a plain MP3 (no re-encode), the tags carried, the result checked (frames, duration, a clean ffmpeg decode), the original kept in the recovery folder, every step journaled and undoable (`library.riff_wrapped_mp3.undo` puts the original back); a preview, a confirmation and an execute, never automatic. `off` lists the files with their layout and no offer (a preview marks them `report`) | [`riff_wrapped_mp3_repair`](settings/audio.md#setting-riff-wrapped-mp3-repair) |

`damaged_source_container` names what a damaged source's bytes hold (RIFF/WAVE under `.mp3`, for
example) in `review.damaged_sources.list`; see the damaged sources.

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Previous: [Duplicate copies](duplicate-copies.md) · Next: [Plex synchronization](plex-synchronization.md)
