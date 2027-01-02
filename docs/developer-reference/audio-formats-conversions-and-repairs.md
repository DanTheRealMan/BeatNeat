# Audio formats, conversions and repairs

**[Developer reference](../developer-reference.md)** · Previous: [Scanning, inventory and paths](scanning-inventory-and-paths.md) · Next: [Identification and the MusicBrainz mirror](identification.md)

The format registry (`audio/formats.py`) maps each extension to a backend with the same contract: a
container check before staging, managed values read back and an audio digest that must not change.
Conversions and repairs are separate journaled operations with managed recovery and Undo.

## Trimming the start and end of a song

The parts, from the contract to the interfaces:

| Module | What it does |
|---|---|
| `domain/audio_trim.py` | `TrimRequest`: one planned cut, in samples, bound to the file's size and time |
| `audio/mp3_trim.py` | `read_stream`, `plan_cut`, `build_cut`: the frames, the numbers and the new stream. Pure functions over bytes |
| `audio/flac_trim.py`, `audio/pcm_trim.py` | The same for FLAC, WAV and AIFF |
| `audio/trim_tags.py` | Which tags go, which are set and which refuse the file |
| `audio/audio_trim.py` | `plan_trim` (reads only) and `write_trimmed` (writes a copy and proves it) |
| `application/audio_trim.py` | One preview item in plain words, the files beside the song, the space needed |
| `db/trimmed_audio.py` | Which fingerprint and which research the Library row has after a trim and after its Undo |
| `automation/audio_trim_operations.py` | `audio.trim.*` over the lossless repairs' transaction |
| `automation/media_repairs.py` | `MediaRepairs`: the confirmed batch, the steps, the recovery and the Undo of every repair |
| `automation/recovery_transaction.py` | The file steps, what the files say after a stop (`standing`), and why a step failed (`words`) |
| `automation/repair_owners.py` | Which program works on a repair (`at_work`), and whether this one may still write |
| `automation/repair_recovery.py` | The start: `MediaRepairs.recover` for each kind of repair |

**How an MP3 is cut to the sample.** A decoder drops the encoder delay plus 529 samples at the start
and the padding minus 529 at the end (the LAME header). `plan_cut` chooses the frames and fills those
two numbers, 12 bits each:

- The first kept frame starts at least 1,056 samples before the cut: 576 for the half of the previous
  granule that overlaps, 480 for the filter bank's memory. Those samples are hidden.
- A frame's data can begin up to 511 bytes before it (255 in MPEG-2), in space earlier frames left
  free. When the first kept frame needs such bytes, a silent frame of the same kind goes in front and
  carries them at its end. Its side information has no data of its own.
- A stream recorder's first frames can point to data before the file. A frame no decoder can play is
  replaced by a silent one of the same length in samples. A frame of which half can be played cannot
  be kept or replaced exactly, so the cut is refused with the shortest start cut that works.
- Windows' decoder plays a new `Info` header frame as music, and would take its bytes for the data of
  a frame that points before the file. So the rule above also holds for the file's own first frame.
- A file without a gapless header gets one. Without its own LAME record the header says `Lavf` and
  nothing else: FFmpeg reads the delay and padding only behind a name it knows. The quality analysis
  reads a bare `Lavf` as no encoder.

A decoder that ignores the header plays the silent frame, 1,056 to 2,207 samples before the cut and
less than a frame after it. In a file that had no header frame it can play that one too, as silence.
`Mp3Cut.document()` gives the exact numbers (`header_ignored`).

**What may not be trimmed yet.** Other formats, 8-bit and 32-bit FLAC, float or compressed WAV, RF64,
free-format MP3. Add one only with a proof like `tests/unit/audio/test_mp3_trim.py`, which compares
every kept sample of real encoder output.

**Adding a tag that describes the whole audio:** `trim_tags.stale_value` names it, and the plan then
removes it. `tests/unit/audio/test_audio_trim.py` lists what goes and what stays.

**Adding a tag that holds places in the audio:** `trim_tags._dj_data` or `_TIMED` names it, and the
file is refused; `pcm_trim._PLACES` does the same for a WAV or AIFF chunk.

**Adding a repair that replaces a song's file:** make it a subclass of `MediaRepairs`. It names its
journal, makes and verifies the new file inside `_working`, hands it to `_swap_in`, and says how the
Library follows (`_follow`, `_follow_original`). It writes no step of its own. All of it runs inside
`_alone`, which refuses a write-protected song and one that another repair works on. A repair whose
record keeps its decisions journals the record (`library_before`, `_remembered`), so a start can still
update it after a scan. Then:

- add it to `repair_recovery.recover_repairs`;
- add it to `MORE_KINDS` in `tests/unit/automation/repair_bench.py`. `test_v0910_repair_kills.py` stops it
  at every step, and asks after a start, an Undo, a rename, a deletion and a cleanup of one hidden file
  whether the song is there once.

**Writing tags in a trim:** cut the bytes, do not read and write them again. mutagen drops a comment
without a name, replaces Latin-1 text, and knows only one of two APEv2 names that differ in case
(`tests/unit/audio/test_audio_trim_metadata.py`). `trim_tags.rehearse` does everything but the write,
so the preview refuses what the trim could not do.

## Tempo and initial key

`audio/tempo_signal.py` uses local FFmpeg and optional NumPy to measure onset periodicity
and tonal profiles. Songs of at least 45 seconds have three 15-second windows. Shorter
songs use one or two. Unknown lengths use at most 45 seconds at the start, with a 12-second
key estimate. Tempo and key vote independently and either may be undecided.

For a three-window MP3 or FLAC batch read on Windows, a compatible FFmpeg can read three
positions in one process. `application/windows_measurement.py` uses `ReOpenFile` for
independent offsets. Each read-only descriptor must match the guarded file before and
after decoding. Only those inputs and the two output pipes are inherited. Each window
is trimmed separately before concatenation. The combined read must exit cleanly with no
diagnostic and exactly 992,250 bytes of mono 11,025 Hz 16-bit PCM. A short or noisy read
is discarded. Cancellation stops the read without publishing an estimate.

For separate reads, one analysis thread can process the last PCM buffer while the decoder
seeks to the next place. Each place needs at least 90% of its samples and at most one
error line per 15 seconds. There can be at most three for the song. Decoder observations
and the measurement checkpoint commit together. A completed failure or abstention closes
that kind of unattended work until the size, date or decoder rule changes. A person may
retry it. An earlier undecided field remains labelled unconfirmed and cannot propose a tag.

A place in a healthy Ogg Vorbis file can come back a little too long. After a seek, FFmpeg does
not know the block before the first one it reads. Its clock is then wrong by up to a quarter of
the difference between a long and a short block, and `-t` stops by that clock. The usual encoder
gives up to 448 samples too many. `read_window` accepts at most 2,032 (the largest difference
the format allows, counted at the output rate) and cuts them off the start. A longer answer
still counts as interrupted.

The excerpt for paid recognition (`audio/recognition_excerpt.py`) uses the same limit and then
keeps exactly the approved length. The wrong clock can also end a place early. The excerpt is
then read once more, 127 ms further. It is still refused when no audio follows its end.

If an initial read returns no audio, `audio/measurement_windows.py` can retry an MP3
inside a RIFF/WAVE wrapper with a leading ID3 tag. The inspector must locate a continuous
Layer III frame run in the declared, unclamped `data` chunk. The run must reach the end
of that chunk with only optional padding and an ID3v1 tag after it. The retry and later
seeks use `-skip_initial_bytes` with the verified frame offset. A scan of the whole
wrapper cannot authorize a retry.

[Beat tracking method](https://www.ee.columbia.edu/~dpwe/pubs/Ellis07-beattrack.pdf),
[Tonal profiles](https://pubmed.ncbi.nlm.nih.gov/7134332/),
[NumPy license](https://numpy.org/doc/stable/license.html)

`library.tempo_key.measure` accepts one exact inventory path and returns its in-memory estimates.
With `compare_tags`, it requires the same size, modification time and SHA-256 before and after
reading the tags and audio. It rounds BPM to a whole number and converts the key to tag spelling.
The comparison holds a field with multiple or unreadable values. The strong-evidence policy
holds proposals until the estimator can produce a separate strength grade.

The batch plan counts inventoried tracks and filters supported formats and policies in SQLite.
Its run freezes candidate identities and checkpoints ordered results in short batches.
Native tags rule out held fields before decoding begins. Workers follow the saved process and
file-read limits. The run retains paged results and continues the frozen scope after a pause,
stop or interruption. The checkpoint tables follow ordinary operation-run retention.
With concurrent research enabled, measurement can run beside media writes. Each estimate is
bound to the observed source identity and Preview checks the exact current bytes again.
Tempo, key and mood recheck the worker's path and file revision after the page's reads
settle. A detected replacement loses the new result and its decoder verdict. A disconnected
root leaves the track pending. This check precedes the writer transaction so a slow drive
does not hold the database lock. A replacement between that check and commit can escape
detection if the inventory path, file size and modification time still match.
When Continue observes that a desktop run's owner has ended, it first records that exact
interruption. The successor then copies the original scope and committed measurements.

A single-track preview measures the current bytes itself. A batch preview checks the guarded
revision and calculates the whole-file SHA-256 before accepting any saved proposal.
Each preview keeps the latest manifest, inventory ID,
current values and field policies in the database for up to 20 minutes. A short SQLite
transaction confirms that the preview is current and binds the single-use Review execution
snapshot. The approved decision is specific to the tag write. Projection and Undo use the
ordinary metadata transaction path.
`automation/tempo_key_review.py` sorts the saved readings of a run for a choice of tags and of
what happens to a value (`domain/tempo_key_choice.py`). The desktop page and the batch preview use
the same code, so the preview plans what the page listed. `db/tempo_key_readings.py` reads the
readings in pages by their place in the run and says whether the Library still has the exact file.
A tag that has the measured value in another spelling is no change
(`application/tempo_key_comparison.says_the_same`).

For tag transactions, the manifest binds the supplied integer BPM and initial-key spelling.
`audio/musical_tags.py` verifies the staged audio payload, the unrelated tags and the exact chosen
values using native MP3, FLAC, Ogg Vorbis, Ogg Opus and MP4 tag names.
[ID3 frame definitions](https://id3.org/id3v2.4.0-frames),
[Picard tag mapping](https://github.com/metabrainz/picard-docs/blob/main/tag_mapping.py)

## Local mood analysis

The optional `mood` extra pins CPU PyTorch, Transformers and ONNX Runtime. The guided installer
downloads the pinned LAION CLAP checkpoint and the original Essentia ONNX files. It stages verified
HTTPS downloads before publishing the add-on's model directory. The app loads verified local
files and computes all results on the CPU, without a network request.
[LAION CLAP checkpoint and licence](https://huggingface.co/laion/clap-htsat-unfused/tree/79b58ed25fc00386262a2bea4b19fd21dc4310a0)
[Essentia model page](https://essentia.upf.edu/models.html)
[Essentia licence file](https://essentia.upf.edu/models/LICENSE)

`audio/mood_signal.py` decodes ten seconds from the track's centre as 48 kHz mono PCM. The Energy
classifier uses five CLAP prompts per pole. The Feel (valence) classifier uses the emoMusic MusiCNN
regressor. `audio/essentia_signal.py` resamples to 16 kHz and forms 96-bin Slaney log-mel windows
for the Essentia heads. The MTG-Jamendo mood/theme score supplies the main four-label suggestion.
The five binary heads can supply a suggestion if MTG-Jamendo abstains. A confident conflict yields
Unknown. Each classifier estimates confidence from its margins and predicted pole or label, with
a fixed 80% gate. Raw values, measured bands, confidence and reviewer-selected bands are distinct.

`automation/mood_batch.py` uses bounded chunks over a frozen inventory scope. Each checkpoint
keeps the observed source identity and commits its projection together with the measured result.
`track_mood_observations` stores separate Energy and Feel (`valence`) choices for the current inventory
source. The Review operation compares a single-use `review_id` and checks the exact source bytes
before it changes an axis. A change to the inventory's path, size or modification time invalidates
the projection. Verified musical-tag Apply and Undo carry it in the same source-checked transaction.
Playlist rules read the indexed confirmed bands and include counts of otherwise eligible tracks
with an Unknown band in their exact preview.

Preview rechecks the source and requires an empty mood tag. Apply consumes the single-use
confirmation through the existing Review execution snapshot and staged musical tag writer.
The writer keeps the other tags and audio intact. History Undo restores the original file.
`automation/mood_batch_write.py` writes many of them: it is the BPM and key batch
(`tempo_key_batch_write.py`) with the mood writer.

`automation/tag_batch_writes.py` is the record and the Undo of both batches:

- `record_batch` puts the written files into `bulk_write_runs` under the run's id, also when the
  write stopped early.
- `record_earlier_batches` runs once at a start of the server. It records the writes of earlier
  versions whose plan is still in the store, because only the plan names all decisions of one Apply.
  A plan that can't be read goes to the diagnostic log and stops no other.
- A change that the journal left open, because its drive went away or the Library was locked, joins
  its run once the journal has settled it. Until then every start and every Undo looks at that plan
  again.
- `TagBatchRuns` answers `…batch.writes` and `…batch.undo` from those rows and the journal. An Undo
  first finishes the open changes of its run. One that it can't finish is in `left_out` with the
  reason. While one Undo of a run goes on, a second is refused.

### The Mood tool's page

- `ui/mood_page.py` is a `FillsPage`, a `MeasuringPage` with the Undo of whole Applies. Its list pages through `library.mood.readings`; "every
  measured track" is the same page without a run.
- `ui/mood_songs.py` holds the readings (`MoodSong`, `MoodSongs`) and the place of each on the map.
  The confidence decides how far a track is from the middle. An unsure one stays between 40 and 60%.
- `ui/mood_map.py` paints the map. Up to 4,000 tracks are dots; more are shaded in 50 by 50 fields.
  The dots and the pick are two cached pictures, so moving the pointer paints neither again.
- `ui/mood_map_view.py` puts the map and its table side by side as two views of one pick.
- `ui/mood_pane.py` is the pane beside both: one track, a corner or the picked tracks.
- Mood carries explicit choices between the list and map by path. After a choice, later list
  pages leave other suggestions unticked. `MoodViewRepository` remembers the view
  (`ui-mood-view-v1` in `app_settings`).
- **Fill** plans with `library.mood.batch.preview` as a run and compares the plan with what was shown.
  What changed is left out and planned again, so one confirmation covers exactly one plan.
- `ui/measuring_fills.py` (`FillsPage`) is the Undo of whole Applies, for Mood and for BPM and key.
  `fill_kind` names the tool's operations. The journal keeps the fills, so the page offers them again
  after a restart. It asks with the shared page's `ask_undo`.
- Undo of an older fill leaves the entry of a track alone that was written again since
  (`FillUndone.operations`).
- The shared page keeps the Undo of every single track it wrote in `changes` until the window closes:
  after another Apply, and after other readings were opened. This holds for all measuring tools.
- `listed_rows` are the list's own rows, `ready_rows` those of the view that is shown. The map replaces
  only `ready_rows`, so the list keeps its ticks.
- `how_far` gives the number of tracks that were read and what is left open, from `left_open` of
  `library.mood.readings`. `left_words` puts it under the headline, with the chosen files by name.
- **Confirm** calls `review.mood.confirm` for each track with the `review_id` that was shown. Undo of
  confirming writes the earlier bands the same way.

### Held-out benchmark

The calibration replay used the public DEAM ZIPs with the fixed artist-disjoint partition from the
mood calibration study. It decoded 758 excerpts at 17.5 to 27.5 seconds. The fit, calibration and holdout
contained 394, 163 and 201 excerpts. Annotations average the corresponding 2 Hz human arousal
and valence (Feel) ratings, with a neutral band of 0.10 removed. Tracks and artists are disjoint across
partitions. The old three-prompt baseline remains reproducible with
`scripts/evaluate_clap_reduced_mood.py`.

The fit partition fixes the signed contrast thresholds by balanced accuracy. The calibration
partition fixes the means and scales of two absolute margins and fits a regularized logistic
correctness model with label-specific intercepts. The four matching app coefficient sets live in
`audio/mood_profile.py`. CLAP Energy and the Essentia binary heads use the full partition.
emoMusic Feel uses 2014 artists absent from 2013 to screen known training overlaps. MTG-Jamendo
uses the 2013 Free Music Archive cohort for fitting and calibration. Held-out predictions
contribute to the following evaluation only.
[DEAM dataset and licence](https://cvml.unige.ch/databases/DEAM/)
[DEAM methodology](https://doi.org/10.1371/journal.pone.0173392)

| Measurement and cohort | Correct / accepted | Holdout | Accuracy | Coverage |
|---|---:|---:|---:|---:|
| Energy, full | 134 / 142 | 201 | 94.4% | 70.6% |
| Feel, overlap-screened 2014 | 26 / 26 | 87 | 100.0% | 29.9% |
| Four-label mood, full | 49 / 59 | 201 | 83.1% | 29.4% |
| Four-label mood, 2013 FMA | 31 / 35 | 104 | 88.6% | 33.7% |
| Four-label mood, overlap-screened 2014 | 11 / 16 | 87 | 68.8% | 18.4% |

The replay took 498.4 seconds with one worker, about 54.8 wall-clock hours extrapolated to 300,000
eligible tracks. Per-model CPU phase measurements put the inference projection at roughly 41
single-core hours. Both projections are estimates and omit the inventory and full-file SHA-256 costs.

<details>
<summary><strong>MP3 duration headers and MPEG frame checksums</strong></summary>

- `audio/mpeg_header_repair.py` walks complete MPEG Layer III frames. A VBRI version 1 header can
  be patched when the existing table width, scale and frames per entry can represent the exact
  frame boundaries. The first seek segment starts at the VBRI frame. Delay and quality fields
  and every byte outside the counts and table stay the same.
  [FFmpeg MP3 demuxer](https://www.ffmpeg.org/doxygen/trunk/mp3dec_8c_source.html),
  [Android VBRI seeker](https://android.googlesource.com/platform/frameworks/av/+/22831131c9d770933ac68d83588691ff3878e33e/media/extractors/mp3/VBRISeeker.cpp)
- Only the explicit duration repair asks for the new manual repairs. A skipped version 1 VBRI
  frame with empty side information and an unusable table can be replaced with Xing or Info.
  A broken first frame requires equal native PCM with and without that prefix. In either case
  the remaining stream must be complete. Manual gap removal can rebuild a missing or
  malformed header from the final frame positions. The automatic path retains the gaps.
- `audio/mpeg_frame_damage.py` reports structural damage by frame, byte offset, time and
  duration. It checks side information and the bit reservoir. A header-only repair can
  keep borrowed frames at the start and uninterpreted bytes between confirmed runs. It
  verifies all retained bytes and the decoded PCM. Gap removal requires intact frames,
  at most 20 locations and no conflicting length evidence. Leading zero padding over
  4,096 bytes is a gap requiring a choice.
- `check_lengths` compares frame and byte counts, LAME music length and TLEN. A VBRI
  count can include its own frame if the byte count fits. Clearing an internal gap without
  an extra choice requires an exact frame count and a byte count that excludes the gap.
  A count including gaps could come from a later repair. A count starting at the first
  audio frame can also include some gaps yet equal the count starting at the seek header.
  The check considers sums of complete gaps up to one header's size. Either ambiguity
  leaves the file unchecked.
- TLEN alone never proves padding. If it exceeds the surviving audio by more than two
  stream frames, even a single unplayed first frame or a gap cannot be removed. A
  header-only repair keeps the longer tag byte for byte and reports both durations in
  `tlen_warning`. A replacement VBRI header also requires the listener's choice then.
  `needs_choice` excludes uncertain files from execution.
  After approval, send just those paths in `accept_uncertain_gaps` for both a fresh preview
  and execution. The receipt and Activity retain the locations.
- The desktop uses the long server timeout for this synchronous preview. Only execution
  has an operation run with cancellation. Cancelling the preview would need a server run
  and cancellation checks in the preview itself.
- The MPEG checksum covers the low 16 bits of the header and the audio frame's side information.
  Verification checks exact before-and-after bytes outside each listed checksum. The MPEG CRC
  uses polynomial `0x8005` and initial value `0xffff`. The LAME tag's own CRC follows a different
  calculation.
  [LAME MPEG checksum writer](https://android.googlesource.com/platform/external/lame/+/c4cbe47910d2ece1617411206c6b5e4ffbe09360/libmp3lame/bitstream.c)
- `automation/repair_files.py` runs the four repairs behind one preview and one confirmation. It
  calls the parts of the single operations and journals nothing itself, so Activity, the start-up
  recovery and the older Undo operations need no change. A new repair joins it in `repairs_for`.
- `automation/audio_repair_operations.py` binds the plan to the source and stages the confirmed
  repair. For checksum work, it requires a clean source decode and a clean staged decode with
  ffmpeg's checksum verification enabled. It compares PCM length and SHA-256 and checks tag
  preservation before promotion. Manual replacements, first frames and gaps require clean
  native float PCM with the expected sample count. The staged file must match the digest of
  the verified bytes. A TLEN change must match the exact values in the preview. Automatic
  duration header repairs leave MPEG checksums alone.
  [FFmpeg MPEG audio decoder](https://www.ffmpeg.org/doxygen/trunk/mpegaudiodec__template_8c_source.html)

</details>

<details>
<summary><strong>Lossless WAV/SHN to FLAC conversion</strong></summary>

A self-contained feature behind a narrow integration surface.

- `domain/lossless_conversion.py`: the rules: sources, target and staging names, sidecars, the
  INFO-to-Vorbis mapping, lossless sample formats. 8-bit audio becomes exact 16-bit FLAC.
- `audio/lossless_codec.py`: the ffmpeg/ffprobe adapter: argument lists, `-n` (never overwrite),
  a bounded `run_streaming` with a watchdog, STREAMINFO / Vorbis / WAV INFO readers.
  `FfmpegCodec.availability` resolves `ffmpeg_executable` and the ffprobe beside it, the same way
  the fingerprint executable (fpcalc) is resolved. A run stopped by Cancel raises
  `LosslessCodecCancelled`, so the file's outcome is `cancelled`; any other codec error is a
  failure, whatever its message says.
- `db/lossless_conversion_repository.py`: the append-only journal of migration
  `0058_lossless_conversion_events`; its allowed transitions are in `TRANSITIONS` and in the SQL
  trigger.
- `application/lossless_conversion.py`: the service: candidates, a preview with a confirmation
  digest, execute with verification, promotion without replacement, `_move_to_managed_recovery` of
  `duplicate_recycle`, Undo, and `recover_interrupted_conversions` for startup.

Its only couplings to the rest of the application:

- `AutomationService._lossless_codec`: the codec factory that tests replace.
- `_register_converted_file`: the one hook through which a new FLAC joins the Library, a
  `scan(selected_files=[flac])` that inventories the FLAC through the format registry.
- `audio.format_conversion_tags.read_conversion_tags` maps WAV ID3, missing values from INFO
  and attached Shorten tags for both conversion paths. The preset binds `tag_plan_sha256` to
  the confirmation, checks it before staging and before promotion, and verifies the staged
  tags and front cover with `verify_flac_tags`. The scalar `vorbis_comments` dictionary remains
  for existing clients. The tag plan also covers multiple values, identifiers and artwork.
- `_retire_converted_file`.
- The three-line WAV/SHN partitions at the top of `process_library`, `preview_full_auto` and
  `execute_full_auto` (`_split_lossless_conversion_sources`).
- `history`, `transaction_recovery` and the startup recovery of `ui/app.py`.
- `diagnostics._SUPPORTED_SCHEMA_REVISIONS`.
- The settings profile (`ffmpeg_executable` is machine-local) and Settings > Audio and formats > Formats and conversion (`ui/lossless_conversion_settings.py`). In the
  desktop, the Sound workshop does it (0.9.11): the chips for WAV and SHN fill the `suffixes` of
  `library.sound`. The old Convert to FLAC window, which no menu opened
  since 0.8.44, was removed in 0.8.62; its operations stay for HTTP, MCP, the CLI and Full Auto.

</details>

<details>
<summary><strong>The Sound workshop in the desktop</strong></summary>

Since 0.9.11, Format conversion, Audio leveling and Trim song starts and ends open the workshop with
their step chosen (`tools_open_audio.open_sound_workshop(step=...)`).

| Module | What it does |
|---|---|
| `ui/sound_workshop.py` | `SoundWorkshop`: one chain and one head, moved to the page that the chain needs (`route`) |
| `ui/sound_steps.py` | `SoundSteps`: the check, the list, saving and Undo of new files |
| `ui/sound_workshop.py` | `SoundLeveling`: same loudness alone, in place |
| `ui/sound_trim.py` | `SoundTrim`: cutting silence alone, in place, on the Trim page (`ui/audio_trim_page.py`) |
| `ui/sound_kinds.py` | `KindChips`: only these kinds of files. `library.sound.plan` counts each kind (`kinds`) |
| `ui/sound_samples_panel.py` | Before and after for the selected song, made by `automation/sound_listening.py` |

- **The songs go along** from page to page (`MeasureScope.take`). An album or a folder reaches the
  Trim page as the paths of `pass_on` in the plan.
- **Trim has the silence values of Settings.** A cut that makes new files has those of its step.

What `library.convert_formats` does, for the API, MCP, the CLI and Full Auto:

- **The server plans as a run** (`RUN_SPECS`), with progress and Cancel.
- **What became of each file is the journal's answer** (0.9.10): `conversion_files` gives each entry of
  a confirmation. A run that failed or was interrupted has no result.
- **What the sound loses** is `ConversionAudioPlan.quality_loss`. "Same samples" stands only for
  `identical_pcm`.
- **Continue after an interruption:** `execute` accepts the claim of the run it goes on from
  (`_goes_on` follows `resumed_from`) and keeps that run's journal entries. `settle` finishes or takes
  back an entry in the middle first.
  - A run is continued only once. So `OperationRunManager.resume` asks `continue_problem` before it
    stores the next run: the drives, the settings and the room of the files that are left.
  - The bound plan keeps its `placement` (0.9.10). `confirmed_conversion` returns it as `request`, so
    a window that did not make the plan can plan the rest in the same way.
  - `PlaylistUpdateBatch.went_on` takes up a playlist only when it is exactly a file that this
    conversion, its Undo or a start wrote (same file, bytes and time).
- **Folders of the new files (0.9.11):** the proof of a new file names the folders that were made for
  it (`made_folders`). After an Undo, `remove_made_folders` takes away those that are empty. A folder
  that was there before isn't named and stays.
- **Undo on a full disk:** the original's checked copy is made beside its place before the new file
  goes. Without room for it, the new file stays and the Undo can be asked again.
- In-place Undo restores sound evidence from the journal while the current run, candidates
  and decision stay together. The run keeps its original fingerprint. A recheck still needs
  matching source facts, matching proposed fields and an unconsumed manual approval. Tag edits
  record the reason for reopening Review and the run in `review_before_write`.
- A removed output leaves the inventory only when its verified snapshot matches the row
  and its path is still vacant. A repeat Undo makes no change. The journal records a
  `settlement` code on failure so Continue can distinguish interruption from cancellation.
- Tests: `test_v0910v_conversion_goes_on.py` (a program killed at each step),
  `test_v0910v_conversion_full_disk.py`, and for the workshop `test_v0911_sound_goes_on.py` and
  `tests/ui/test_v0911_sound_*.py`.

</details>

<details>
<summary><strong>The format registry</strong></summary>

`audio/formats.py` is the one registry of native containers (`MEDIA_FORMATS`,
`SUPPORTED_MEDIA_SUFFIXES`, `media_format_for_path`). A `MediaFormat` carries its extensions, its
tag system, the cover MIME types it embeds as they are, the sample rates and channel counts the
audit treats as ordinary, the MPEG layers an MPEG format may carry, the integrity description that
`system.media_formats` reports, and the backend module of each native container.

| Format | Write path | Notes |
| --- | --- | --- |
| MP3 | ID3 (`audio/id3_writer.py`) | MPEG layer III; the only format that embeds WebP as is |
| MP2 | ID3 (`audio/id3_writer.py`) | MPEG layer II or III |
| M4A/MP4 | `mp4_writer` | `audit_structure` is `None`: the MP4 box walk stays in the audit |
| FLAC | `flac_media` | Vorbis comments (`vorbis_comments.py`) |
| Ogg Vorbis | `ogg_media` | Vorbis comments (`vorbis_comments.py`) |
| Ogg Opus | `opus_media` via `ogg_media` | OpusTags (Vorbis comments and `METADATA_BLOCK_PICTURE`) |
| APE | `ape_media` | APEv2 items |
| WMA | `asf_media` | ASF attributes |
| AIFF | `aiff_media` | Embedded ID3v2, with bounds and linear PCM sample counts verified |
| WavPack | `wavpack_media` | APEv2, with block extents and sample groups verified |
| Musepack | `musepack_media` | APEv2, with the audio boundary verified for SV7 and SV8 |
| DSF | `dsf_media` | Embedded ID3v2 after the DSD channel blocks, with the pointer checked |
| WAV | `wav_media` | An `id3 ` chunk and the `LIST`/`INFO` texts, with linear PCM frames verified |
| DSDIFF | `dff_media` | An `ID3 ` chunk in the `FRM8` container, with the sound properties verified |
| Matroska, WebM | `matroska_media` (with `matroska_layout` and `ebml`) | SimpleTags by level and `cover.jpg`/`cover.png` attachments, written by BeatNeat's own EBML writer |

For Opus the staged digest binds the complete OpusHead, including pre-skip and output gain,
audio packets with granule positions, and binary data flagged for preservation after OpusTags.
Opus writes require one contiguous logical stream with complete pages and valid CRCs.
[Ogg Opus encapsulation](https://www.rfc-editor.org/rfc/rfc7845.html)

AIFF validates the FORM size, individual chunk bounds, and the declared sample count against the
sound chunk. Its staged digest covers every byte outside the ID3 chunk and the FORM size field.
AIFF-C support covers linear PCM. [Apple AIFF specification](https://mmsp.ece.mcgill.ca/Documents/AudioFormats/AIFF/Docs/AIFF-1.3.pdf)

WavPack checks consecutive block groups, the declared sample count and whether any block is hybrid.
Tag and cover staging hash all encoded blocks and preserve any legacy ID3 tags. Apply keeps hybrid
files at their exact current path so their correction files stay paired through writes and Undo.
The path-change check also holds moves and removal when it finds a correction file at the source
or destination. FFmpeg may reject a legacy ID3v1 trailer when decoding a WavPack file.
[WavPack block format](https://www.wavpack.com/WavPack5FileFormat.pdf) ·
[WavPack command-line documentation](https://www.wavpack.com/wavpack_doc.html)

Musepack SV8 validates the stream-header checksum, audio packet lengths and the stream end marker.
SV7 verifies frame lengths across little-endian word boundaries, the final sample count, any
required synthesis flush frame and the final zero padding. Files with uncertain boundaries stay
read-only for tags and covers. The staged digest covers the full encoded stream, including its
ReplayGain data and any SV8 seek or chapter packets.
[Musepack SV7 reference decoder](https://www.musepack.net/index.php?pg=src)
[Musepack SV8 specification](https://mutagen-specs.readthedocs.io/en/latest/mpc/sv8.html)

DSF checks the sample count against the full DSD blocks and requires its optional ID3v2 tag to
start exactly after the audio. Staging verifies the format header and every DSD byte. Full-decode
measurements use 176.4 kHz PCM while the library records the original DSD rate.
[Sony DSF file format specification](https://dsd-guide.com/sites/default/files/white-papers/DSFFileFormatSpec_E.pdf)

WAV validates the RIFF size, chunk bounds and complete linear PCM frames. Tags go in the `id3 `
chunk, written by the shared embedded ID3 writer. The writer's `after_tag_saved` hook then gives
the `LIST`/`INFO` list the written values of the fields whose value the write changes
(`INAM`, `IART`, `IPRD`, `ICRD`, `IGNR`, `ITRK` or `IPRT`), compared with the source's merged
view (the hook receives the source's `inspect` metadata), and reads them back. It copies every
other entry's bytes as stored (pad byte included) and up to 7 trailing zero bytes, removes the
entries of a cleared field, adds new entries at the end of the list and adds a list at the end of
the file when there is none. `ManagedID3Values.riff_info_text` (`wav_riff_info_text`) stores a
text as Windows-1252 when every character fits and the bytes are not other UTF-8 text, else
UTF-8; texts end with a NUL. With `riff_info` off, `write_readiness.staging_refusal` refuses at
preview a plan that clears a field the INFO list still holds (`wav_media.kept_info_clear`).
Remembered `audio_payload` checks of `.wav` and `.wave` files carry version 2
(`file_checks.check_version`), so digests stored before the INFO list was left out are measured
again. The
reader and the tag editor take an INFO value for each field the ID3 chunk lacks; inspection
version 5 reads WAV rows again. The tag snapshot lists each INFO entry (`INFO:<id>`), so an
unmanaged entry that changes refuses the write. The staged digest covers every byte outside the
ID3 chunk, the INFO lists and the RIFF size. More than one INFO list, a malformed list or one
over 256 KiB refuses writes but not reads. `wav_riff_info_tags` reaches the writer through the
write plan: `mutation_plan.bind_wav_riff_info` / `riff_info_choice` set
`ManagedID3Values.riff_info` where a plan is built (the tag editor, Review's Apply on both the
desktop and the service, and `isolated_writes`), and the manifest stores `riff_info: false` only
when it is off. Off, the hook keeps the INFO list and refuses a clear of a field the list still
holds. `wav_processing` = `tag_in_place` takes `.wav` out of
`service._split_lossless_conversion_sources`, so Full Auto and `library.process` treat it as an
ordinary track.
[RIFF INFO list](https://www.loc.gov/preservation/digital/formats/fdd/fdd000416.shtml)

DSDIFF checks the 64-bit `FRM8` size and chunk bounds, the leading `FVER`, one `PROP`/`SND `
with `FS`, `CHNL` and `CMPR`, one sound chunk that matches the compression type, and at most one
`ID3 ` chunk. A chunk named `id3 ` (another spelling) is kept and not read, and leaves the
file read-only for tags and covers. Uncompressed DSD must hold complete channel bytes. The staged digest covers every
byte outside the ID3 chunk and the container size, so `DIIN` and `COMT` are kept byte for byte.
DST-compressed files are read; `require_writable` and both writers refuse them.
[DSDIFF 1.5 specification](https://dsd-guide.com/sites/default/files/white-papers/DSDIFF_1.5_Spec.pdf)

Matroska and WebM (0.8.62) are read and written by three modules of BeatNeat's own; nothing
in the lockfile reads Matroska.

- `ebml` reads and writes EBML elements (IDs, sizes, the unknown-size marker, Void, CRC-32)
  from bytes in memory and raises `EbmlError` for anything it cannot bound.
- `matroska_layout.read_layout` walks the EBML header (DocType `matroska` or `webm`,
  DocTypeReadVersion 4 at most) and every top-level element of the Segment through a 64 KiB
  window (`HeaderReader`, which also enforces EBMLMaxIDLength and EBMLMaxSizeLength); a Cluster
  of unknown size is scanned child by child to its end. `quick=True` (a scan) stops at the
  first Cluster and adds what the SeekHead names. `require_indexes` refuses a SeekHead entry
  that names another element and a Cues position that names no Cluster. The Cues are walked by
  offsets along the Cues tree only (Cues, CuePoint, CueTrackPositions, CueReference: a Cues
  master anywhere else is a damaged index), one child at a time, and compared as a digest
  (`cue_digest`). `audio_state` hashes the Tracks, the Info without its Title and every
  Cluster's children without Void, CRC-32 and Position, and says for each Cluster whether its
  stored Position names its place; `kept_digest` hashes the EBML header, Chapters and every
  element BeatNeat does not know.
- `matroska_layout.plan_relayout` gives each top-level element the Void elements after it. A
  changed element that fits its space is written there with the rest left Void (a one-byte gap
  is closed by a wider size field); a new Tags or Attachments element goes into a Void before
  the first Cluster when it fits. Otherwise the space grows (Tags get 4 KiB of padding), the
  SeekHead and Cues are regenerated with every position mapped (a position keeps its stored
  width when the new value fits; the plan is repeated until sizes and bytes settle), and a known
  Segment size is rewritten. A moved Cluster's Position (before its first block) is patched to
  its new value in its own width, or replaced by a Void of the same size when the value no
  longer fits, and the Cluster's CRC-32 is recalculated (`Plan.patches`, `_cluster_patches`).
  `apply_plan` rewrites the staged copy in place: ranges moving towards the start first, in
  file order, those moving towards the end in reverse order, then the new bytes and the patches.
  The writer's verification refuses a Cluster whose Position named its place before and no
  longer does.
- Duplicates leaves out a Matroska or WebM file with a video track through 0.8.61's
  `application/video_tracks`: `matroska_media.matroska_video_tracks` (the Tracks element before
  the first Cluster, bounded; None when the tracks cannot be read) is the reader under both
  format keys (`matroska`, `webm`) of `VIDEO_TRACK_READERS`, and `matroska_contains_video` is in
  `VIDEO_FINDING_CODES`. Both formats are in `READ_ONLY_VIDEO_FORMATS`: under Include the index
  still decides them (`VideoTrackIndex.leaves_any_out`, `stored_condition` in SQL) and leaves
  their videos out.
- `matroska_media.has_only_audio_tracks` (beside `has_video_track`, cached the same way) is
  True when every track is audio (TrackType 2), False for any other track (video, subtitles,
  a complex, logo, buttons, control or metadata track, or none) and None when the tracks
  cannot be read. `automation/content_mismatch_operations` proposes the `.mka` name (kind
  `mka_name`, `application/mka_names`) only for a True `.webm` or `.mkv` file while
  `matroska_rename_to_mka` is on, and renames it with the content-mismatch rename (one
  `extension_changes_plan` under `content-extension:v1`).
- `matroska_media` parses Info, Tracks, Tags and Attachments (every CRC-32 is checked),
  recognizes the FFmpeg tag layout (`tag_layout`: user tags only in Tags without an explicit
  TargetTypeValue, with FFmpeg's names or an `Lavf` muxer), maps each SimpleTag to a field
  (`field_of`) and edits Tags SimpleTag by SimpleTag: a changed value rewrites only its
  TagString, keeping its language, default flag and nested SimpleTags; untouched Tags and
  SimpleTags are copied as stored; a Tag written into in the Matroska layout gets an explicit
  TargetTypeValue. Only untargeted, default-language SimpleTags are managed. The tag snapshot
  (`tag_preservation._capture_matroska`, tag system `matroska`) lists every SimpleTag as
  `MKV:<level>[:<targets>]:<NAME>` (nested ones under their parent), the Info Title and every
  attachment. A staged copy is read again before promotion: the audio and kept digests, the Cues
  (each position as its Cluster's index), the SeekHead's targets, the managed values or the
  tag-editor patch, the MusicBrainz identifiers and the preservation snapshot.
- `ManagedID3Values.matroska_ffmpeg_names` carries `matroska_ffmpeg_names` into the plan
  (`mutation_plan.bind_wav_riff_info` and `matroska_choices`, at the same places as the WAV
  choices); the manifest stores `matroska_ffmpeg_names: false` only when it is off.
- WebM's `MediaFormat.artwork_mime_types` is empty: `artwork_mutation` refuses a WebM cover
  before anything is staged, and the backend refuses it again by DocType.

[Matroska (RFC 9559)](https://www.rfc-editor.org/rfc/rfc9559.html) ·
[EBML (RFC 8794)](https://www.rfc-editor.org/rfc/rfc8794.html) ·
[Matroska tagging](https://www.matroska.org/technical/tagging.html) ·
[Matroska attachments](https://www.matroska.org/technical/attachments.html) ·
[WebM container guidelines](https://www.webmproject.org/docs/container/)

</details>

<details>
<summary><strong>Media backends</strong></summary>

A backend is a `MediaBackend` (one module-level `BACKEND` per module: `mp4_writer`, `flac_media`,
`ogg_media`, `opus_media`, `ape_media`, `asf_media`, `aiff_media`, `wav_media`, `dsf_media`,
`dff_media`, `matroska_media`). It provides `inspect`, `read_front_cover`,
`read_compilation_flag`, `stage_metadata_copy`, `replace_artwork_in_staged_copy`,
`audio_payload_digest`, `audit_structure` and `require_writable` (the writer's own source
preconditions, which write readiness asks without writing).

</details>

<details>
<summary><strong>Dispatch through the registry</strong></summary>

Callers never compare suffixes. `audio/media.py` (`inspect_media`,
`read_media_embedded_front_cover`, `read_media_compilation_flag`, `media_audio_payload_digest`)
and the transaction entry points in `audio/id3_writer.py` (`stage_id3_copy`, `stage_artwork_copy`,
and `replace_artwork_in_staged_copy` with the reviewed `expected_media_suffix`, because staged
artwork copies have a neutral `.stage` name) dispatch through the registry. MP3 and MP2 stay on
the ID3 path with their MPEG layer check.

`application/audio_integrity.py` runs the backend's `audit_structure` inside its identity-checked
read, then the shared parser and the technical checks with the format's rates and channels.

Shared helpers: `tag_support.py` (positions, image signatures, managed-value verification,
staging preconditions) and `vorbis_comments.py` (FLAC and Ogg field mapping). `synthetic_media.py`
builds byte-template fixtures for tests and for `seed-uat --format`.

</details>

<details>
<summary><strong>Codec mismatches</strong></summary>

`CodecMismatchError` (an `ID3WriteError`) separates "the payload is another codec" from a damaged
structure. `_require_mpeg_payload` reads the first MiB in 64 KiB steps with a 3-byte overlap (the
same windows always give the same verdict). A codec mismatch is diagnosed (`detected`, and
`mpeg_frame_offset` through `audio_integrity._find_frame_run`).

</details>

<details>
<summary><strong>Adding a format</strong></summary>

A new format needs:

- a registry entry in `audio/formats.py`;
- a backend whose writer verifies the managed values and whose audio digest excludes every tag;
- a call to `audio/tag_preservation.py` in its staging and artwork writers (see "Tag
  preservation" under [The write path](the-write-path.md));
- plain-language texts for its finding codes in `domain/source_damage.py`;
- a synthetic builder in `synthetic_media.py`;
- the per-format parametrizations in
  `tests/integration/test_v0741_multiformat_file_transaction.py` and
  `tests/unit/automation/test_v0741_multiformat_full_auto.py`.

</details>

<details>
<summary><strong>Derived bit rates</strong></summary>

`audio/mp4_samples.read_mp4_audio_samples` (`Mp4AudioSamples`) is a bounded walk of the first
`soun` track (`tkhd`, `mdhd`, `stsz`/`stz2`, `stts`) and of every top-level `moof`
(`traf`/`tfhd`/`trun` of that track, with `mvex/trex` defaults); `_Malformed` and any bound give
`None`. `mp4_reader._technical` uses it only when Mutagen's rate or length is 0. The equivalent
derivations for other containers are `id3_reader._audio_bytes_bitrate` (from the first frame to
the APEv2/ID3v1 trailer) and `asf_media._data_object_bitrate`.

- Fixtures: `synthetic_media.write_m4a` / `mp4_aac_bytes` (plain or fragmented; `avg_bitrate`,
  `media_header_duration`, `padding`).
- Tests: `tests/unit/audio/test_v0758_derived_bitrate.py`.

</details>

<details>
<summary><strong>RIFF-wrapped MP3s</strong></summary>

- The case: an MPEG audio stream (format tag `0x0055`) inside a RIFF/WAVE container under an
  `.mp3` name, possibly with an ID3v2 tag before the RIFF header. ffmpeg refuses it ("invalid start
  code ID3 in RIFF header"); `review.damaged_sources.list` lists it with `container` `wav` under
  `.mp3`.
- `audio/riff_mp3.py`: `inspect_riff_mp3(path)` (a `RiffMpegLayout` or None), `is_riff_wrapped_mp3`,
  `remux_to_mp3(source, staged, layout)` (a `RemuxResult`) and `verify_remux(ffmpeg, layout,
  result)`. The remux is lossless: the ID3v2 tag, the MPEG frames and the ID3v1 tag are copied
  byte for byte into a plain MP3, never re-encoded.
- `automation/riff_wrapped_mp3_operations.RiffWrappedMp3Operations`, operations
  `library.riff_wrapped_mp3.candidates`, `.preview`, `.execute`, `.undo`, `.journal`:
  - `candidates` (read-only) pages the damaged sources (current inventory files of the
    `damaged_source` pipeline, by path) and lists the RIFF-wrapped ones with their layout and, with
    `riff_wrapped_mp3_repair` = `offer` (default), the `library.riff_wrapped_mp3.preview` offer;
    `off` lists them without an offer. `AutomationService.list_damaged_sources` carries the same
    offer.
  - `preview` (read-only) binds each named file's bytes (size, time, SHA-256) and its layout (the
    frames' span and count, the ID3v2 tag's span, the ID3v1 tag) into a confirmation id; under
    `off` the files are marked `report`.
  - `execute` (the preview's confirmation; an operation run that stops between files) journals
    each file in `riff_mp3_repair_events` (`db/media_repair_journal.RIFF_MP3_REPAIR_SPEC`):
    `STARTED` (the source's size, time and SHA-256); the plain MP3 written beside the file under a
    hidden staging name and checked (plain MPEG, the same frame count, duration and frame bytes as
    the source stream, a clean ffmpeg decode of the expected length, the same tags): `STAGED`; the
    original moved to managed recovery (`<recovery folder>/riff-mp3-repair-recovery/<id>/<name>`,
    `RECOVERY_NAMESPACE`: a byte-verified copy, then the source removed): `ORIGINAL_RECOVERED`;
    the MP3 claims the original name atomically while it is free and is verified by SHA-256:
    `REPAIRED`. The file is scanned again, audited and fingerprinted. A later failure restores the
    original when the path is free and journals `FAILED`. A file that arrived at that path keeps
    its bytes and the verified original remains available in recovery.
  - `undo` puts a `REPAIRED` file back: the original's recovery copy is proven and staged beside
    the file, then the MP3 (unchanged since, by SHA-256) goes to managed recovery and the original
    takes the free name, verified (`automation/recovery_transaction.reinstate`, 0.8.63). An
    interrupted `ORIGINAL_RECOVERED` entry is undone the same way (a staged copy left beside the
    file goes to recovery too), and a `STAGED` one from the recovery copy it named. Outcomes
    `UNDONE` or `UNDO_FAILED` (retryable).
  - Nothing is ever deleted: the original stays in recovery after the repair, the MP3 after an
    Undo. Bounds `MAX_PATHS` (256) and `MAX_CANDIDATES` (1,000).
- Fixtures `tests/unit/audio/riff_fixtures.py`. Tests: `tests/unit/audio/test_v0801_riff_mp3.py`,
  `tests/unit/automation/test_v0801_riff_wrapped_mp3.py`,
  `tests/unit/automation/test_v0801_damaged_riff_offer.py`.

</details>

<details>
<summary><strong>Counted MPEG durations</strong></summary>

- `audio/mpeg_duration.py`: `parse_frame_header`, `read_vbr_header`, `count_frames` (a resync
  needs two confirming frames), `measure_mpeg_duration` (the first 512 KB counted in full, then
  middle and end windows of 128 KB; reasons `vbr_without_header`, `first_frame_differs`,
  `header_disagrees`).
- `id3_reader._read_technical_metadata` replaces the duration and bit rate when the count differs
  from the header's estimate by 0.5 s or more, and keeps the estimate in
  `header_duration_seconds` (`InventoryRecord.header_duration_seconds`; column added to
  `inventory_records` by `0072_inventory_header_duration`).
- `CURRENT_METADATA_INSPECTION_VERSION = 4` with `metadata_inspection_current`: version-3 rows of
  non-MPEG files stay current.
- `domain/duration.effective_local_duration(header_estimate=)` and
  `header_duration_note(header_estimate=)` take the estimate at every call site (read through
  `getattr`, since tests pass namespaces). `domain.duration.header_duration_is_unreliable` feeds
  Full Auto's `header_duration_unreliable` hold.
- `audio_integrity.audit_version_current`: a `media-structural-v4` result stays current unless
  the file's length was counted (the counted-length audit was `media-structural-v5`; the current
  `AUDIT_VERSION` is `media-structural-v6`). Finding
  `fingerprint_duration_estimate`.
- Research re-checks affected saved runs through resolver `34-counted-duration` (see the resolver
  list).
- Tests: `tests/unit/audio/test_v0785_counted_durations.py`,
  `tests/unit/db/test_v0785_header_duration_migration.py`.

</details>

<details>
<summary><strong>Audio-quality measurement</strong></summary>

- `audio/quality_analysis.py`:
  - `read_header`: mutagen per container; `read_lame_tag` for the Xing/Info/LAME tag (`-V n` only
    from a genuine LAME tag); DRM from `.m4p`, the MP4 sample description or ASF
    content-encryption objects.
  - `decode_profile`: one ffmpeg run per window with `-af astats,ebur128` at the original rate,
    s16le PCM on stdout capped at `MAX_PCM_BYTES`, stderr parsed into damage versus
    non-conformant messages, and a second `-f md5` output for a FLAC. It decodes the whole file,
    else three windows with the tail decoded past the end.
  - `analyse_file`: statuses `analysed`, `header_only`, `decoder_missing`, `failed`; cancellable.
- `audio/quality_metrics.py` is pure Python on 16-bit PCM (no numpy): flat runs by `bytes.find`,
  frame energies (stride 4), the TT DR meter, completeness, the stereo side level, a packed real
  FFT of 2048 points over 96 frames, and `spectrum_shape` (the sharpest drop above 8 kHz, found by
  prefix sums). It costs about 1.2-1.5 s of Python per 4-minute MP3 besides ffmpeg.
- Tests: `tests/unit/audio/test_v0788b_quality_metrics.py` (synthetic PCM),
  `tests/unit/audio/test_v0788b_quality_analysis.py` (ffmpeg-made files: MP3 transcode, fake FLAC,
  24-bit padding, MD5, clipping; skipped without ffmpeg).

</details>

<details>
<summary><strong>The audio-quality cache</strong></summary>

- Table `audio_quality_profiles` (migration `0073_audio_quality_profiles`, keyed by
  `normalized_path`). `db/audio_quality_repository.py`: `AudioQualityStore.get_many`, `current`,
  `put_many` (upsert), `copy`, `counts`; `profile_key` (the normalized path);
  `StoredProfile.current_for(size, mtime_ns)`.
- `application/audio_quality.py`: `AnalysisSettings`; `QualityProfiles`, one per audit or
  preview: `prefetch`, then `profile(path, size, mtime)` from the cache, the process memo
  (`MEMO_LIMIT` 50,000; tests call `clear_memo`) or by analysis as
  `duplicate_copies_analysis_on_preview` allows (`off`, `headers` default, `decode`). In
  `headers` mode `prefetch` reads a cluster's missing headers on `HEADER_READERS` (8) threads
  (I/O-bound). `document()` is a result's `quality_profiles`.
- `domain/audio_quality.ANALYSIS_VERSION` is `audio-quality-v1`. Bump it when a measurement
  changes meaning; every cached profile is then stale.
- Test: `tests/unit/db/test_v0788b_audio_quality_migration.py`.

</details>

<details>
<summary><strong>Audio-quality analysis runs</strong></summary>

- `automation/audio_quality_runs.py` `AudioQualityRuns`: `analyze`, `missing`,
  `past_removal_files`. Chunks of `CHUNK` (64) files are admitted like
  `library.fingerprint.missing`, as `library.audio_quality.analyze`, which is in
  `RESEARCH_OPERATIONS`. Run spec `library.audio_quality.missing` resumes `all`.
- `_Analyser` runs `analyse_detached` in a spawn `ProcessPoolExecutor` of
  `duplicate_copies_analysis_workers` (1-8, default 3) processes, one pool per run, because the
  measurements hold the GIL (three threads analyse about half as fast as three processes). With
  one worker it runs inline through `_analyse`; the tests' fake analyser patches that path.
- Service `analyze_audio_quality`, `audio_quality_missing`; capabilities, HTTP routes and MCP
  tools for both.
- Test: `tests/unit/automation/test_v0788b_audio_quality_runs.py`.

</details>

<details>
<summary><strong>Content that does not match its extension</strong></summary>

- `audio/media.py`: `sniff_container` / `sniff_stream` (`_signature`: `ftyp`, `fLaC`, `OggS`, the
  ASF GUID, `MAC`, `RIFF`/`WAVE`, ADTS, MPEG; a leading ID3 tag is skipped) and
  `content_mismatch(path)` (`ContentMismatch`: the extension's format, the content, the suggested
  suffix, `readable_as`).
- `inspect_media` sniffs only when the ID3 reader found no audio (no extra read of an ordinary
  MP3) and returns the backend's result with `content_format`. `inspect_audio_integrity` sniffs
  from its own open handle (64-byte windows) and audits the content's container.
- `write_readiness` and the writer's MP4 guard name the rename the file needs.
- Only `application/comparison_reader.py` can use `audio/legacy_m4a.py` for an
  `.m4a` without `ftyp`. The read-only comparison requires one local, contiguous AAC-LC
  stream, 32-bit offsets and at most 500,000 explicit sample sizes. It binds playback
  headers, edits, decoder configuration, timing, sizes and media bytes. Unknown freeform
  tags, including gapless trim, prevent a sound comparison. No decode is implied.
  Sound version 1002 is separate from the ordinary media payload used by Duplicates.
  A change of method alone cannot prove a tag-only edit. No writer or repair uses this path.
- `automation/content_mismatch_operations.ContentMismatchAudit` is `library.content_mismatch.audit`
  (catalog, dispatch, run spec, HTTP, MCP). Each file is opened once (`media.read_container`, which
  raises where `sniff_container` answers None), so one that can't be opened counts as `unreadable`
  and one of no known format as `unrecognized` (0.9.9). `counts.left_out` are the files of the scope
  the last scan left out (`db/left_out_files`); `not_checked` names the first 1,000 of them
  all. The position of a paused check (version 2) keeps these.
- `ContentMismatchRename` is `library.content_mismatch.rename.preview` /
  `.execute` / `.undo` (`renamable`: never `mpeg_layer_2`, never a suffix no Library format reads).
  Execute builds one plan with `filename_rename.extension_changes_plan` (naming template
  `CONTENT_EXTENSION_TEMPLATE` = `content-extension:v1`; `extension_change_plan` is its one-file
  form), runs `FilenameRenameService.execute` inside `service._plex_playlists().scope(...)`
  (operation kind `library.content_mismatch.rename`; the rename user-data carry rides on it), then
  `service.scan` and `service.integrity_audit` of the targets and `_automatic_plex_after_apply`.
  Undo checks the template and calls `service.undo_filename_rename`. Setting
  `content_mismatch_files`: `write_readiness.media_write_refusal(..., content_mismatch_files=)`
  adds the tool's sentence and `WriteRefusal.next_step`; Full Auto's
  `_full_auto_rename_content_mismatches` renames the preview's `not_writable_codec_mismatch`
  refusals. Desktop: `ui/tool_adapters_tags.ContentMismatchTool` (Tools > Audio files; `has_full_tool`
  False hides the run page's Open the full tool). Tests:
  `tests/unit/automation/test_v08xc_content_mismatch_rename.py`.

</details>

<details>
<summary><strong>Approvals that wrote other values than their candidate</strong></summary>

- `service.approve` -> `_approval_keeps_release` (automatic, `lock_album`, the candidate names
  another album, no exact-values provider) -> `kept_release_candidates` on
  `IdentificationReviewRepository.approve_candidates` / `renew_approved_candidates` ->
  `_new_review_decision(kept_release=True)` records provider `KEPT_RELEASE_PROVIDER`
  (`domain/identification.py`); a renewal without values keeps it.
  `mark_decision_applied` marks such a decision's candidate `proposed` (`mark_candidate_applied(...,
  status=)`).
- `application/approval_divergence.py`: the pure classification (`classify`, `album_role`,
  `folded`, `Policy` from the `album_choice_*` settings), the reasons and the reopen markers.
- `automation/approval_divergence_operations.py` (`ApprovalDivergenceOperations`): `audit` (one SQL
  read of each record's newest approval of a research candidate; `_currency` leaves out
  `resolved_since` / `changed_since`), `preview_reopen` / `execute_reopen` (`_reopen_one`: a run
  `approval-divergence-v1`, the candidate copied with its evidence and `why_json`, the record
  `required`; `_before` journaled as evidence `approval_divergence_reopen`), `undo_reopen`
  (`_undo_one`), `follow_up` (setting `kept_release_follow_up`; called by
  `service._kept_release_follow_up` at the end of `execute_full_auto`).
- Why rules `album.reopened_kept_compilation` and `album.reopened_kept_album`
  (`application/why_rules.py`).
- Tests: `tests/unit/application/test_v08xc_approval_divergence.py`,
  `tests/unit/automation/test_v08xc_approval_divergence.py`,
  `tests/ui/test_v08xc_values_approval_ui.py`.

</details>

<details>
<summary><strong>MP2 audio under an .mp3 name</strong></summary>

- Detection: `audio/media._signature` returns `mpeg_layer_2` when two Layer II headers are
  confirmed in the sniff window; `application/audio_integrity` detects it from the prefix it
  already reads.
- `audio/mp2_conversion.py`: frame headers, the libmp3lame conversion, the tag copy and the
  verification.
- `automation/mp2_in_mp3_operations.py` (`library.mp2_in_mp3.preview` / `.execute` / `.undo` /
  `.journal`): journal `MP2_CONTAINER_SPEC` in `db/media_repair_journal.py` (table
  `mp2_container_events`); the original goes to the managed recovery namespace
  `mp2-conversion-recovery`; the rename fallback goes through
  `filename_rename.extension_change_plan`.
- A standalone conversion reopens Review before rescanning a song with an unresolved
  recording check. A matching fingerprint after conversion cannot settle an earlier
  change to the file. Undo keeps that question open.
- Journal states: `STARTED` (before anything changes, with the source's size, time and SHA-256)
  -> `STAGED` (the Layer III copy encoded and verified beside it) -> `ORIGINAL_RECOVERED` (the
  original moved to managed recovery, byte-verified) -> `CONVERTED` (the copy promoted to the
  name, re-verified); or `STARTED` -> `RENAMED` (renamed to `.mp2`: the fallback when it cannot be
  converted, or the setting's choice); or `FAILED` (nothing changed; after `ORIGINAL_RECOVERED`
  the original is restored). `CONVERTED` / `RENAMED` / an interrupted `ORIGINAL_RECOVERED` ->
  `UNDONE` or `UNDO_FAILED` (retryable).
- Settings: `mp2_in_mp3_container`, `mp2_conversion_bitrate`. The rule registers no rule-conflict
  pair: it concerns a container, not an album choice.

</details>

<details>
<summary><strong>Duration mismatch</strong></summary>

- `domain/duration.duration_mismatch`, `DURATION_MISMATCH_CODE`, `DurationKind` `"mismatch"`
  (`review_duration_comparison`, `duration_anomaly_phrase`): the decoded audio runs far longer
  than the header says.
- The structural audit version is `media-structural-v6`
  (`audit_version_current(duration_seconds=, decoded_seconds=)`).
- Deep Research sets `self._track_state.duration_mismatch` in `_research_track` (for the length
  comparison the header's length replaces the inventory's decoded length) and adds the marker in
  `_finish`. Full Auto lists it in `_IDENTITY_HOLD_MARKERS` and checks the record at the top of
  `_full_auto_release_rules_gate`.
- Setting `duration_mismatch_hold` (desktop row in `ui/rereview_settings.py`).

</details>

<details>
<summary><strong>Audio-quality reads of a changing file</strong></summary>

- `audio/quality_analysis.file_state` / `changed_while_read` compare size, mtime and file id
  (`st_ino`) before and after a read (`AudioQualityRuns._analyse`, `analyse_detached`); the stored
  cache key stays (size, mtime).

</details>

<details>
<summary><strong>Audio leveling</strong></summary>

- `automation/audio_leveling_operations.py` scopes the count and measurement to indexed,
  available Library roots. It checks the file's identity before and after a local FFmpeg
  measurement and retains per-file checkpoints in `AudioLevelingStore`. Measurement reads
  inventory and checkpoints in normalized path order. The run saves a skipped row with
  the path and reason for each unsupported format, without decoding it. These rows count
  toward progress and appear in `source_keys`. Only eligible files count toward
  `potential_count` and `completed_count`. A run with over
  20,000 readings needs an explicit choice of up to 20,000 tracks per write preview.
  A shorter walk cannot report completion. Before planning, the saved readings must
  match the finished run's list of source paths, even after a pause and resume.
  If FFmpeg reports NaN or negative infinity for momentary loudness, the meter accepts that window
  as silence only when all four consecutive 100 ms intervals independently have zero RMS.
  A final interval shorter than the first has no full window but still contributes to the peak.
  Album measurements combine loudness blocks and
  use the loudest peak across a complete album, with disc and track positions and a verified
  membership snapshot. [FFmpeg EBU R128 filter](https://ffmpeg.org/ffmpeg-filters.html#ebur128)
- `automation/leveling_review.py` lists one saved measurement for another method, level or target
  (`domain/leveling_preview.py`), and leaves out tracks with loudness tags when `missing_only` is
  true. Only **Re-encode** needs its own measurement. Each listed track has a `change` key. A
  preview with `chosen` leaves out a track whose key is another one by then. Only the preview looks
  at files and folders. `check_album` says what holds an album (`ALBUM_…` texts, with file names).
  The folder is read as a scan reads it (`filesystem/discovery.scanned_entries`): what a scan leaves
  out, such as a linked file, can't hold an album. A junction folder is scanned, so its files count.
- `domain/audio_leveling.py` derives the gain from integrated loudness and bounds it by
  **-1 dBTP** before quantization. MP3 uses steps of about 1.5 dB. For Ogg Opus at **-23 LUFS**,
  Tags only writes the relevant signed Q7.8 `R128_TRACK_GAIN` or `R128_ALBUM_GAIN` comment
  with the header output gain intact. The tag stage checks identical decoded PCM.
  [Ogg Opus tag definitions](https://www.rfc-editor.org/rfc/rfc7845.html#section-5.2.1)
- `audio/mp3_frame_gain.py` binds the eligible frame layout, exact source bytes, uniform
  gain steps and stage hash. It verifies the complete decoded stream at the expected amplitude
  ratio within a bounded rounding tolerance. A stage that fails the frame or decode proof is
  refused.
- `audio/aac_global_gain.py` does the same for AAC-LC in M4A files. `audio/mp4_samples.py`
  (`read_mp4_audio_layout`) locates every sample of the one audio track in `mdat`. The module
  reads the AudioSpecificConfig and parses each frame down to its Huffman codes
  (`aac_huffman_tables`, generated from FFmpeg's `aactab.c` by
  `scripts/aac_huffman_tables.py`, which `tests/unit/audio/test_aac_huffman_tables.py` checks)
  without dequantising. The parse must
  end at each frame's last byte. Then it moves every used `global_gain` by the same steps, in
  place, so no box changes. It refuses HE-AAC (object types 5 and 29, an explicit SBR extension
  or an SBR fill element), coupling channels, program config elements, prediction, gain control,
  960-sample frames, a declared program reference level and a layout that doesn't match. The headroom follows every scale factor and
  noise energy. A channel that uses no global gain keeps it. Verification checks the exact
  staged bytes, then decodes both files with FFmpeg's AAC decoder and compares every sample with
  `before x gain`.
- In a lossless gain run, measurement checks every AAC frame (`AacHeadroom`, or a tags-only
  reason). Preview takes MP3's step rule (at or below the target, within the peak ceiling) and
  binds the current `audio_leveling_aac_gain`. A file that can't take the gain, including one
  whose headroom is too small, gets `gain_method` `tags`, and an album with such a track goes
  tags only as a whole.
- Frame gain (MP3 and AAC) takes the stage's true peak from `domain/audio_leveling`
  `frame_gain_peak_dbtp`: the measured peak of the same bytes, rounded up to the meter's three
  decimals, times the proven gain, plus the decode-compare's tolerance. It needs no second decode.
- `audio/format_conversion_codec.py` applies gain to decoded samples and reuses the format
  conversion verifier. A lossless stage must match the independent gain-adjusted PCM reference.
  A permitted lossy stage must pass format, full decode, length, sound and fingerprint checks (see
  [What proves a lossy file](#what-proves-a-lossy-file)). Every stage is also held against the
  source read without any filter (`audio/song_sound.py`), times the gain: `audio/song_level.py`
  takes 200 picks a second of each channel and compares them for every 0.1 s, 0.5 s and the whole
  song. Every sample counts for one question: is a second silent that is loud in the song? The
  rooms (`LevelRoom`) were measured on made-up songs. (The Sound workshop's own check,
  `audio/planned_level.py`, knows every step.) Both physical methods reject a stage whose decoded
  true peak cannot be proven at or below
  **-1 dBTP**. A lossy encode can produce different peaks from the preview.
- `automation/audio_leveling_writes.py` claims the exact preview for one run, stages files
  through `FormatConversionTransactions`, and publishes with verified backups and journal
  receipts. Changes to gain clear stale loudness tags. Physical **Both** verifies the staged
  album, measures the new audio and writes residual track and album tags before publication.
  An incomplete or failed physical album is held. Continue uses the run's durable checkpoints
  and reconciles its journal. Undo verifies the committed file and its recovery copy before
  restoring original bytes.

See the [desktop workflow](../user-guide/tools.md#audio-leveling) and the
[automation recipe](../automation.md#level-audios-playback-loudness).

</details>

<details>
<summary><strong>The Sound workshop's engine</strong></summary>

`audio/sound_engine.py` (`FfmpegSoundEngine`) does the work that `domain/sound_plan.py` describes
as `SoundEngine`. It reads the songs it is given, and writes only the staged file.

One FFmpeg run makes a file. It reads the song, works in 64-bit floating point and encodes once.
The same samples go to BeatNeat through a pipe, which hashes them.

`audio/sound_filters.py` builds the filters, in this order:

- **Cut** keeps whole samples. A song that is only cut keeps every other sample as it was.
- **Mono or stereo** mixes the channels by their loudspeakers, not by their number, and so that no
  sum can clip (`audio/speaker_layouts.py`). The channel for low effects is left out. A file with
  three or more channels that doesn't say where they belong is refused. FFmpeg and fpcalc can't mix
  one or two channels that are marked as back or side. `ordinary_names` calls these mono or stereo
  for the formats that have no such marks, for the sample to listen to and for the copies that
  fpcalc reads. It moves no sample: the copy of a new file is made from the samples that were
  proven, and their hash is compared.
- **Rumble** is a fourth-order Butterworth high-pass.
- **Tone** uses the shelves and bells of the audio EQ cookbook.
- **Range** has one gain for all channels and looks 50 ms ahead. 2:1 or 3:1 begins at -48 dB, and
  sounds at about -24 dB keep their level.
- **Loudness** is one gain.
- **Limiter** works on four times the samples (two or one at higher rates). It aims 0.5 dB below
  the ceiling, because the way back to the file's sample rate can raise a peak. At 44.1 kHz it
  leaves everything up to 21.8 kHz as it is (21 kHz without soxr).
- **Rate**, then **dither**: triangular noise of one step, for every lossless file whose samples
  were changed or come from a lossy song. The source SHA-256 is its seed, so the same song gives
  the same file.

`audio/ffmpeg_abilities.py` runs each filter once on a click. A step is offered only if FFmpeg knows
its filters and the click comes back at its place. Without soxr, FFmpeg's own resampler works with a
longer filter.

Before anything else, the engine reads the whole song with `audio/song_sound.py`. A FLAC or WavPack
that fails its own checksum is refused by name: its wrong sound would go into the new file exactly,
and nothing later could tell.

`prove` decodes the finished file and measures it. Then it compares:

- An unchanged lossless song: every sample with the song itself (`identical_pcm`).
- A changed lossless file: every sample with what went into the encoder
  (`identical_transformed_pcm`), and the recording by fingerprint.
- A lossy file: its length, its sound and the fingerprint (`duration_and_fingerprint`), as below.

The fingerprint compares the file with the song after every step before Loudness. A song that has
a usable one must give one to its new file.

The file and the samples it is compared with come out of the same filters. If a filter gave silence,
both would be silent. So `audio/planned_level.py` holds every changed or lossy file against the song
as it was, read once more without the steps:

- From the plan alone it works out the least and the greatest level that each tenth of a second may
  have: from the gain, the tone curve, Range and Limiter, and the mix to mono or stereo.
- A gap, a silent end, and a half second or a whole song that is too quiet or too loud are refused.
  A song without steps may differ by 0.7 dB. The more the steps do, the wider the bounds are.
- Silence in the song itself, or a song that is nearly silent, is no fault.
- Some songs go above the limit when they are read: a lossy one, or one that loses its highest tones
  with a lower sample rate. The samples then lack the tops of the waves, and the right file seems too
  loud. Only then the song is read once more, 12 dB quieter, and everything is judged again.
- This works without fpcalc. For 4 minutes of stereo it takes about half a second.

If samples in a row lie at the highest number there is, and the song has none of these, the tops of
the waves were cut off. Then the file counts as above 0 dBTP, whatever the meter says.

On an album without gaps, `Context` names the songs before and after. The engine reads up to
20 seconds of them, so that the filters pass the seam as in one long song. Two resampled songs meet
exactly when the first one ends on a sample that both rates have, as every song of a CD does. An
excerpt for listening is made the same way.

A song of a few seconds lets the loudness of the one before it through. So `Neighbour.before` names
that song, and the engine reads back through as many songs as it needs. Give the whole chain: None
says that nothing plays before a song. Without it Range could jump at the seam.

</details>

<details>
<summary><strong>Splitting an album in one file (0.9.13)</strong></summary>

`library.split_album.*` turns one long FLAC or WAV and its cue sheet into one FLAC for each song. It has no
write engine of its own: `FormatConversionTransactions` writes each song, with its journal, hidden stages,
recovery and Undo. No table and no setting were added.

| Module | What it does |
|---|---|
| `application/cue_segments.py` | The sample range of every song, or the reason why the sheet doesn't fit |
| `application/split_album.py` | Which sheets are for the file (`sheets_for`), and which letters they use (`decode_sheet`) |
| `application/split_album_find.py` | The Library's files of ten minutes and longer, folder by folder |
| `application/split_album_plan.py` | Tags, name and place of each song, and every problem by song |
| `audio/album_split.py` | `cut_song` cuts by sample numbers; `JoinedSongs` proves all pieces together |
| `application/split_album_writer.py` | The order: read the big file, write all stages, prove, then publish |
| `application/split_activity.py` | One row in Activity for all songs of a split |
| `automation/split_album_operations.py` | The four operations, the plan of one confirmation, and the optional move |

- **Letters.** Automatic decoding is certain only for valid UTF-8 or marked text. Name and tag matches
  rank guesses. A manual selection overrides the guess.
- **Cue sheets.** Only INDEX 01 starts a song. Later indexes stay inside it. Equal INDEX 00 and 01
  mean no pause. PREGAP and POSTGAP set `gaps` without adding samples. Repeated FILE names must match.
  `separate_intro` defaults to false. A positive `intro_samples` can become a separate song 0.
  Its raw FLAC number and total must read back exactly, even though normal tag reads treat zero as unknown.
- **Undo.** The preview and Activity count songs in the last local Plex snapshot for this configuration
  by inventory ID, path, size and modification time. Partial coverage never establishes a zero count.
- **Samples.** A WAV is read by BeatNeat itself. A FLAC is decoded by FFmpeg and must agree with the
  checksum in its header. Cutting starts a little before a song, and once more from the beginning of the
  file when that doesn't give the planned samples.
- **Plan.** The preview stores a `format_conversion_plans` row of its own kind. It is used once and holds
  the size and date of the big file, the sheet's bytes, the folders and every shown value.
  When all targets match a previous split, the preview checks each committed file's identity,
  size and SHA-256 before clearing its name warning. It issues no new confirmation for those paths.
- **Duplicates.** `audio_origin_repository` knows a song's big file by the journal, so neither is offered
  because of the other.
- **At a start** the conversion's recovery takes back a split that stopped half-way. Continue on a split
  whose songs all have their places only registers them and does the optional move.

The page is `ui/split_album_page.py`, with `split_album_editor.py` for the songs of one album and
`messages_tools_split.py` for its texts.

</details>

<details>
<summary><strong>What proves a lossy file</strong></summary>

<a id="what-proves-a-lossy-file"></a>

The Sound workshop, Format conversion and Audio leveling use the same three checks.

**Length.** The new file must be as long as the song, to the sample. Three formats differ a little at
the end: AAC has up to 1,024 samples more, MP3 up to 47 more, and FFmpeg keeps the last 24 samples
of a speech-quality Opus file to itself. FFmpeg 4.4 also plays an Ogg Vorbis file to the end of its
last packet, up to 1,024 samples more. That passes only if the file itself says the right length.

**Sound.** `audio/sound_likeness.py` lays what went into the encoder beside what the new file
plays. `SoundPicks` takes about 700 samples a second of each channel, and the peak of every 20 ms,
while the sound streams by to be hashed. So nothing is read a second time for it. It refuses:

- another level, for the whole song or for half a second of it;
- a gap of 20 ms or more, or a click;
- another sound, a sound that comes later, or one that is turned upside down;
- channels that changed places or became alike;
- lost highest tones, or a constant offset.

The bounds are far outside of what the encoders did to several thousand made-up songs. Below about
45 kbps for each channel only a coarser look is fair. For 4 minutes of stereo it takes 0.4 seconds.

**Fingerprint.** It tells whether both are the same recording. A song of a few seconds or a very
even one has none that is usable. Then the comparison of the sound is enough, but below about
20 kbps for each channel the file is refused.

Two kinds of MP3 are read with care (`audio/odd_mp3.py`):

- One that changes between mono and stereo is decoded into the temporary folder first. FFmpeg
  starts its filters again at the change and would lose what they held back.
- One whose header says fewer frames than there are is refused, because FFmpeg would leave out a
  part inside of the song. Repair its length header first.

</details>

<details>
<summary><strong>The numbers of a sound plan</strong></summary>

`application/sound_check.py` reads and measures, `sound_choice.py` decides, and `sound_rows.py` puts
the decision into words. A `SongPlan` holds all that the engine and the write need.

**What is measured.** Steps that change nothing leave the chain first: a neutral tone curve, a cut
without silence, a loudness within the tolerance. When nothing is left, no file is made.

- The gain counts what is kept, without the silence that is cut away.
- When the rate, the channels, a cut or a tone step change the signal, the song is measured after
  them, before the bits are cut. `SongPlan.measure_rate_hz` is the lower one of the old and the new
  rate.
- A gain has two decimals and is rounded down. Less than 0.1 dB is no change.

**The peak limit** is `SongPlan.peak_limit_dbtp`. It goes with the plan into the gain, the proof and a
second try:

| The plan has | Limit |
|---|---|
| Peak limit | the ceiling a person chose, also for a song that is below it already |
| Same loudness, or a song made quieter so that it doesn't clip | -1 dBTP |
| any other change of the samples, or a lossy format | 0 dBTP |
| the same samples in a lossless format | none |

`SoundProof.over_db` says how far the finished file is above it. `SongPlan.quieter` then plans the
second try, 0.1 dB more than that and from 1 to 3 dB in all. An album with one gain takes the
largest of its songs for all of them.

**What the row says about the new file** comes from the same plan as the file. `sound_sizes.py`
estimates its size from the rate, bits, channels, kept length and gain. The estimates of FLAC and
ALAC start from the size of the song itself, because only that says how well it packs.
`sound_estimate.py` adds what every song costs, however short it is.

**Large scopes.** `SoundWorkshop._in_library` counts a whole Library by its names and reads only the
songs it lists. The list of a check is sorted out once (`_Groups`), until another song is checked or
written.

</details>

<details>
<summary><strong>Listening before and after</strong></summary>

`application/sound_samples.py` prepares what a person hears before the Sound workshop writes.

`typical_songs` picks five songs from what the library already knows
(`db/sound_facts_repository.known_songs`: the scan, the quality profile and the origin check). It
measures nothing.

- The reasons are the loudest, the quietest, the one the steps change most, the worst source, and
  an ordinary song.
- A reason needs at least two songs whose values differ. When nothing is known, songs come from the
  list, and `Why.FROM_THE_LIST` says so.
- `place` tells the loudest from the second loudest. "Another five" passes the songs already heard
  as `leave_out`.
- The silence at the ends of a song isn't in the database. A caller that has searched for it puts it
  into `KnownSong.silence_seconds`.

`make_sample` makes 30 seconds of one song. It renders them like the real file, with a quarter of a
second more on both sides that is left out again: an encoder would take the cut for a sudden start.
`FfmpegListeningEngine.compare` (`audio/sound_comparison.py`) then decodes the new file and lays
both into one 24-bit WAV:

1. Before, as it is.
2. After, as it is.
3. The louder one, turned down to the other. It is left out when both are within 0.05 dB.
4. Only the difference, with both equally loud.

A second of silence follows each stretch. Both sounds go through the same filters, so what is equal
stays equal: a song that only changes its lossless format leaves exact silence. The sample rate is
at most 48 kHz. `SoundSample.start_seconds` says where each stretch begins.

Samples live in `<cache>/temp/sound_samples/<id>-<pid>.p<start>/`. `SampleFolder` keeps the last
twelve and removes all of them when it is closed. A few seconds after the window opens,
`remove_old_samples` removes the folders of every BeatNeat that no longer runs.

`ui/sound_listening.py` (`SoundListening`) plays a sample. All stretches are in one file, so a
change is a jump inside it (`PlaybackEngine.move`), and the first new sound comes after less than
0.1 seconds. Stop the widget before you close the folder, because Windows keeps an open file.

`tests/sound_fixtures.FakeListeningEngine` makes real small samples without FFmpeg.

</details>

## Tags, copies and marks of the Sound workshop

What a new file gets, and how BeatNeat knows it later (0.9.11):

- `domain/chapters.py` (0.9.12): the rules without files. `as_held` says what a format keeps of the
  marks and names the rest, `after_cut` moves them, `same_marks` compares them.
- `audio/chapters.py`: `read_chapters` and `write_chapters` for ID3 `CHAP`, Vorbis `CHAPTER001` and
  MP4. `carry_chapters` gives a new file the marks of its song, moved by a cut, and reads them back.
  In the same format, ID3 frames keep all their parts.
- `audio/mp4_chapters.py` (0.9.12): the chapter track of an MP4 file (text and pictures) and its
  `chpl` list. The samples go into an `mdat` box of their own, which begins with `CHAPTER_BOX_MARK`,
  and the offsets of the sound move with the box that holds them. `mp4_media_payload_digest` leaves
  that box out, and the audit doesn't take the pictures for a video.
- `audio/sound_note.py` and `application/sound_marks.py`: the `BEATNEAT_SOUND` tag. `mark_tags` for
  another format, `mark_file` for the same one, `counted_file` for what a file counts as.
- `application/audio_origins.py`: `sound_of` says from the journal what was done to a file, also after
  a rename or a move.
- `application/cue_copies.py`: `cue_for_copies` plans cue sheets with new names.
- `application/sound_followers.py`: `followers` names what goes along, what is measured again and what
  stays.
- `audio/followed_tags.py`: `follow_tags` compares a copy with its original in memory and writes only
  a difference. It then looks again: a second pass that still finds one is an error.
- `application/sound_copies.py`: `copies_behind`, `update_copies` and `was_removed`.
- `application/sound_activity.py`: the words for Activity and Earlier failures.

`copies_behind` reads the journals once and compares sizes and times. It opens a file only when an
original has changed. A copy is written only if its SHA-256 is one that BeatNeat's own writes gave it,
and no write on the way there was a person's decision for that file (`review_decisions.origin`).

**[Developer reference](../developer-reference.md)** · Previous: [Scanning, inventory and paths](scanning-inventory-and-paths.md) · Next: [Identification and the MusicBrainz mirror](identification.md)
