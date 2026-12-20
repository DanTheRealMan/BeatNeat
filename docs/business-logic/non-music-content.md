<a id="content-classes-0796"></a>
# Non-music content

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [The accuracy engine and accuracy evidence](accuracy-engine.md) · Next: [Approved copies, twins and contradictions](approved-copies-and-twins.md)

Comedy clips, sound bites, commercials, station carts, TV themes, test tones, sound-effects CDs and
personal recordings do not fit the usual music groupings. These rules give such content an
appropriate album, artist and metadata that groups similar content together. Each is a setting in
Settings > Albums and releases, below the rule conflicts, and each is registered in the rule-conflict detector
under its own decisions (`content_album`, `content_credit`, `content_date`, `genre`;
[rule precedence](../album-choice-rules.md#rule-precedence)). See
[Non-music content](../album-choice-rules/non-music-content.md#non-music-content).

| Rule | Default | Setting |
|---|---|---|
| Recognising non-music content | Folder and file names (Comedy, Sounds, Carts, TestTones; Hz, dBFS, Jingle, Answering Machine), durations (bites under 30 s), genres, release types (Spokenword, Audiobook) and the decoded audio (speech share; a pure tone, sweep or flat noise) name a class: clip, sound bite, radio bit, commercial, radio promo, TV theme, test signal, sound effects, personal, spoken word or music (`library.content_classes.audit`) | [`content_class_detection`](settings/identification.md#setting-content-class-detection) |
| The grouping shape | A source with three or more distinct clips (copies count once) gets its own album "&lt;Source&gt; – Clips" ("Radio Bits", "Commercials"), with the source as artist and album artist; smaller sources share Comedy, Sound Bites or TV Themes under Various Artists, the source as the track artist (*The Simpsons – Clips*; *Austin Powers* on Comedy) | [`content_grouping_shape`](settings/identification.md#setting-content-grouping-shape), [`content_grouping_min_clips`](settings/identification.md#setting-content-grouping-min-clips) (3) |
| Grouping dates | A single-source grouping takes the year its source first appeared (*The Simpsons* 1989, *Caddyshack* 1980; from the reviewer's `source_years`, or from Wikidata with `lookup_source_years`), a mixed grouping no date; a stale date is cleared (`clear`), and with the album-frames rule (`album_write_original_frames`) the original-date frames with it | [`content_grouping_date`](settings/identification.md#setting-content-grouping-date) |
| The comedy genre | "Comedy" (not "Comedy Performance"); the other classes: Commercials, Radio Promos, Soundtrack (TV themes), Audio Test, Sound Effects, Personal | [`content_comedy_genre`](settings/identification.md#setting-content-comedy-genre) |
| Unidentified sound bites | Artist "[unknown]" on the class's shared album; never an album of their own | [`content_unidentified_artist`](settings/identification.md#setting-content-unidentified-artist) |
| "[no artist]" sound-effects releases | The release's series, else its label, as artist and album artist (LaserLight Digital, Halloween Sound Effects) | [`content_no_artist_credit`](settings/identification.md#setting-content-no-artist-credit) |
| Personal recordings | The private grouping "Personal Recordings" (genre Personal, no date, neutral titles, no names), kept out of research and provider lookups (`library.process` counts them as `skipped_personal_recordings`) | [`content_personal_recordings`](settings/identification.md#setting-content-personal-recordings) |
| Film and TV clips | Credited to the show or film, not the actor ("Caddyshack", not "Bill Murray") | [`content_clip_credit`](settings/identification.md#setting-content-clip-credit) |

- **A real release first.** A clip that is a track of a real release keeps that release; a "[no
  artist]" release still takes its label, and comedy tracks the comedy genre.
- **Read-only operations.** `library.content_classes.audit` classifies the files, and
  `library.content_classes.groupings` returns the values rows (`values`, `clear`, `hold_reason`,
  and the names of the rules applied in `rules`) for Review or a tranche. Neither writes. A hold
  reason cites the setting (`content_personal_recordings = hold`).
- **Speech.** With the machine-local
  [`content_speech_recognition`](settings/identification.md#setting-content-speech-recognition) and
  [`content_speech_model`](settings/identification.md#setting-content-speech-model), a local faster-whisper that is already
  installed, with an already cached model, transcribes untitled speech clips; nothing is
  downloaded.
- **Related settings.** A values row may clear fields
  ([`reviewer_values_clear`](settings/names.md#setting-reviewer-values-clear), see
  [approve explicit values](reviewer-decisions.md#approve-explicit-values-when-research-cannot-offer-the-release)); short
  clips have their own fingerprint rules ([fingerprints](../business-logic.md#fingerprints-and-acoustid)); and keyword
  images and same-name acts shape their representative covers
  ([Artwork](artwork-and-covers.md#artwork-discovery-and-embedding)).

## The speech add-on for untitled clips

Speech recognition of untitled speech clips is an optional add-on, installed and enabled per
computer:

1. Install the pyproject extra `speech` (faster-whisper) on that computer with
   `uv sync --frozen --extra speech`.
2. Set the machine-local [`content_speech_recognition`](settings/identification.md#setting-content-speech-recognition) to
   `local_whisper` there (default `off`).

It runs offline: `content_speech_model_download` = `never` (default) uses only a model already in
the Hugging Face cache (`content_speech_model`); `allow` lets a missing model be fetched once. By
default it runs on the CPU with 8-bit weights (`content_speech_device` `cpu`,
`content_speech_compute_type` `int8`, `content_speech_cpu_threads`). The speech settings are
machine-local and never part of a settings profile. A transcript is evidence for a reviewer only.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [The accuracy engine and accuracy evidence](accuracy-engine.md) · Next: [Approved copies, twins and contradictions](approved-copies-and-twins.md)
