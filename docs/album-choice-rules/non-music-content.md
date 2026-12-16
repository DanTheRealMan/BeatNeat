<a id="the-rulings-of-0796-part-b"></a>
# Non-music content

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Covers](covers.md) · Next: [Approved copies, twins and contradictions](approved-copies-twins-and-contradictions.md)

Comedy clips, sound bites, TV themes, commercials, test tones and personal recordings get their own
groupings instead of being researched like songs. These rules do not change how music is
researched.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Non-music content | Non-music content is classified and grouped from its names and data. | `content_class_detection` (`names_and_signal`) | `names_only`: no audio is decoded; folder and file names, durations, genres and release types decide, and untagged clips without telling names stay music. `off`: nothing is classified; the grouping rules apply only to rows a reviewer gives `library.content_classes.groupings` with a class. |
| Non-music grouping shape | A source with three or more distinct clips gets its own album; smaller sources share their class's album. | `content_grouping_shape` (`by_source_size`), with `content_grouping_min_clips` (`3`, 2-50) | `shared_albums`: every clip goes to its class's shared album under Various Artists. `own_album_per_source`: every identified source gets its own album, even with a single clip. |
| Non-music grouping date | A single-source grouping takes its source's first year; a mixed grouping takes no date. | `content_grouping_date` (`source_first_year`) | `no_date`: no grouping album carries a date; stale dates are cleared. `keep_file_dates`: dates stay as the files have them, so mixed dates split albums in Plex. |
| Comedy genre | The comedy genre is "Comedy". | `content_comedy_genre` (`comedy`) | `comedy_performance`: comedy groupings take the genre "Comedy Performance". |
| Unidentified sound bites | An unidentified sound bite takes the artist "[unknown]". | `content_unidentified_artist` (`unknown`) | `various_artists`: the clip takes the artist "Various Artists" on its class's shared album. `hold`: the clip gets no row; it is held to identify by listening. |
| [no artist] sound-effects releases | A "[no artist]" sound-effects release takes its series or label. | `content_no_artist_credit` (`label_or_series`) | `no_artist`: the release's "[no artist]" credit is kept. |
| Personal recordings | Personal recordings go to a private grouping and stay out of research. | `content_personal_recordings` (`private_grouping`) | `hold`: detected recordings are kept out of research and get no row. `off`: no personal detection; such files are researched and grouped like any other. |
| Film and TV clip credit | Film and TV clips are credited to the show or film. | `content_clip_credit` (`show_or_film`) | `performer`: the artist tag (an actor, a character) is kept as the source. |

**Examples.**

- An untagged 4-second clip in a Comedy folder is a sound bite by its folder and length; an
  untitled chirp is a test signal by its audio.
- A show with many clips gets its own album "The Simpsons – Clips", artist and album artist The
  Simpsons; a film with two clips (Austin Powers) joins Comedy under Various Artists.
- "The Simpsons – Clips" is dated 1989 and "Caddyshack – Clips" 1980; the mixed Test Tones
  grouping has no date.
- Files tagged "Comedy Performance" become "Comedy".
- Unidentified bites on Sound Bites take the artist "[unknown]".
- Halloween Sound Effects (1999), credited "[no artist]": "LaserLight Digital".
- A family voice memo: "Personal Recordings", genre Personal, no date.
- "Caddyshack - Cinderella Story": Caddyshack, not Bill Murray.

<details>
<summary>How the content rules apply</summary>

- **Detection** (`content_class_detection`). Personal markers come first, then the groupings' own
  tags, genres and release types, folder and file-name words, and the audio: its test-signal shape
  (a pure tone, a sweep, flat noise) and its speech share (a voice activity measure; ffmpeg decodes
  up to 40 s). A short speech clip is a sound bite. `library.content_classes.audit` (read-only)
  lists the classes and the proposed groupings; nothing is written without Review or a tranche.
- **Grouping shape** (`content_grouping_shape`). Distinct clips are counted per source (copies
  share a clip key) and class family. A source with enough clips gets `<Source> – Clips`, "Radio
  Bits" or "Commercials" with the source as artist and album artist; otherwise its clips go to the
  class's shared album (Comedy, Sound Bites, TV Themes, Commercials, Radio Promos) under Various
  Artists. Track numbers run 1..N by artist, then title. The groupings arrive as values rows for
  Review or a tranche.
- **Grouping dates** (`content_grouping_date`). An own album takes its source's first year
  (`source_years`, or Wikidata's first date with `lookup_source_years`), else no date; a mixed
  grouping clears the date (`clear: ["date"]`) when a file has one. A no-date grouping also clears
  the original-date frames.
- **Genres** (`content_comedy_genre`). Comedy classes take Comedy; the other groupings take
  Commercials, Radio Promos, Soundtrack, Audio Test, Sound Effects or Personal. A real release's
  comedy track gets a genre-only row.
- **Unidentified clips** (`content_unidentified_artist`). A clip with no source (or "[unknown]")
  takes the artist "[unknown]" on its class's shared album under Various Artists; it never gets an
  album of its own.
- **"[no artist]" releases** (`content_no_artist_credit`). A real release credited "[no artist]"
  takes its series (`release_series`), else its label (`release_label`), as artist and album artist.
- **Personal recordings** (`content_personal_recordings`). Personal markers are a personal folder,
  the grouping's own tags, a voice-recorder name without readable tags, and personal words.
  `library.process` skips such files (`skipped_personal_recordings`) and speech recognition never
  runs on them. The grouping "Personal Recordings" takes genre Personal and no date, with a neutral
  title from the reviewer. A personal recording joins only the private grouping, whatever else
  applies.
- **Clip credits** (`content_clip_credit`). The source is the file name's "Source - Title" first,
  then the album artist, the artist tag, the folder.
- **Real releases.** A clip that is a track of a real release keeps that release and its own first
  release date.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Covers](covers.md) · Next: [Approved copies, twins and contradictions](approved-copies-twins-and-contradictions.md)
