# Titles, track numbers and album frames

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Dates](dates.md) · Next: [Covers](covers.md)

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Another region's title | A file already written under another region's title is not rewritten. | `album_choice_regional_title` (`keep_written`) | `rewrite_original`: the proposal takes research's title, so a file written under another region's title is rewritten when its proposal is approved. |
| Retitled reissue | A retitled reissue takes the title it is generally known and issued under. | `album_choice_retitled_reissue` (`best_known_title`) | `original_title`: the earliest dated edition's title, whatever later editions are called. `group_title`: MusicBrainz's release-group title. |
| Library twin's album title | A regional title follows its library twin's title only when the same recording or the fingerprint confirms the twin. | `album_choice_regional_twin_title` (`confirmed_only`) | `twin_title`: the twin's title whenever it is another edition's title of the album, without the confirmation. `never`: library twins are not read; the regional-title and retitled-reissue rules decide. |
| Album title from the original edition | The album title printed on the decided original edition. | `album_title_original_edition` (`printed_original_edition`) | `chosen_release`: the chosen release's own title. |
| Album title source | The album title is the decided release's own title, not its release group's. | `album_title_source` (`release_title`) | `release_group_title`: the release group's title (a reissue suffix the release lacks is not added). |
| Repeated titles | A song title repeated inside one album or show gets "(2)", "(3)" on its later copies. | `title_repeat_suffix` (`numbered`) | `off`: titles are written as decided; a taken standardized name keeps the file's current name, and the audit lists the albums without proposals. |
| — | A proposal dated as the original but proposed on a later edition takes its track position from the original edition. | `album_choice_track_position_edition` (`original_edition`) | `proposed_release`: the proposed edition's position. |
| — | No track number when the original editions number the song differently. | `album_choice_track_position_ambiguous` (`omit`) | `first_edition`: the earliest edition's position is proposed. |
| Compilation frames on an album write | An album write sets the original-date frames to the album date and clears the compilation flag and a Various Artists album-artist sort, except on a Various Artists original. | `album_write_original_frames` (`align`) | `preserve`: such frames stay as the rip left them, byte for byte, like every other tag the write does not manage. |

A single titled like the act's album (`album_choice_single_title_clash`) is under
[Singles](singles-and-their-later-albums.md); approved regional twins (`approved_regional_twins`)
are under [Approved copies](approved-copies-twins-and-contradictions.md).

**Examples.**

- A file tagged with the US title of a UK album keeps it.
- "Highway Songs", the title of three editions, not the original "Ten Years Gone" of 1975.
- "Breakdance" is retitled "Breakin'" only when the same recording or the fingerprint confirms the
  twin.
- Ministry's Greek-letter title is written "Psalm 69"; T'Pau's US album "T'Pau" is written "Bridge
  of Spies", the original country's title.
- "Rumours (Super Deluxe Edition)" is written "Rumours"; the LP "Rated R" keeps its release's
  title instead of a release group's "R".
- Grateful Dead, Cornell 1977-05-08: the second "Saint Stephen" is "Saint Stephen (2)"; a show
  that plays "Jam" five times numbers four of them.
- Kool & the Gang's Ladies' Night: the 2013 reissue's track 10 of 12 becomes track 1 of 6 of the
  original edition.
- Glitter: track 5 on the US CD, 6 on the Japanese edition: no track number.
- Santana's Abraxas tracks ripped from a 1990 compilation: original date 1970 (TDOR), no
  compilation flag (TCMP) and no "Various Artists" album-artist sort (TSO2).

<details>
<summary>How the title, number and frame rules apply</summary>

- **Regional titles** (`album_choice_regional_title`). A file whose album tag is the title of
  editions from countries that none of the chosen title's editions come from keeps it, marked
  `album title kept: written under another region's title v1`; the album, its date and its release
  stay research's.
- **Retitled reissues** (`album_choice_retitled_reissue`). The title that at least two editions,
  and more editions than any other title (the group's own title included), carry wins; another
  version's title and a reissue series' volume are excluded. It is marked `album titled as it is
  generally known and issued v1`; under `original_title`, `album titled as its original edition
  v1`.
- **Regional twins' titles** (`album_choice_regional_twin_title`). Research reads approved copies
  of the song by the act written under another album title. The twin's title (another edition's
  title of the album, or its proposal of the same release group) is taken when the twin's recording
  is this one or the fingerprints match, marked `album titled as the library twin of the same song
  is written v1`, ahead of the regional-title rule.
- **Printed titles** (`album_title_original_edition`). The decided original edition's title as
  printed: look-alike characters normalized, another script's stylization read through the release
  group's title, and a regional retitle following the original country. It is marked "album title as
  printed on the decided original edition (rule: Album title from the original edition)". The
  regional-title, retitled-reissue and regional-twin rules keep their titles: a best-known title
  carried by more editions is not renamed.
- **The title source** (`album_title_source`). The decided release's own title, with a trailing
  bracketed edition qualifier removed ("Rumours (Super Deluxe Edition)" is "Rumours"; a version
  such as "(Acoustic Version)" stays). The release group's title is used only when the release has
  none, is a reissue series' volume ("Blues Masters, Volume 10" for "Portraits in Blues"), or is
  another version's title ("As Clean as They Wanna Be"). Deep Research and Identification set the
  source for each track, so every rule that names a release's album (the debut, single,
  collection and earliest-release paths among them) follows it; the retitled-reissue,
  regional-title and regional-twin rules may still choose another edition's or a twin's title
  afterwards.
- **Repeated titles** (`title_repeat_suffix`). Copies are numbered in album order (disc, track,
  path): the first copy keeps the plain title and each later copy takes the smallest free number
  from 2; a copy the document does not decide holds its own number. `library.tranche.preview`
  numbers values rows (`title_repeats`); a taken name of a distinct track of the same show is
  written numbered with its title row; `library.title_repeats.audit` lists the Library's repeats. A
  reviewer's title is numbered too. Without the rule, two files of one show titled alike take the
  same standardized name and the second rename is skipped. A copy of the same audio that holds a
  standardized name keeps its name by default. An explicit choice under
  [Taken file names](../user-guide/review-and-apply.md#long-names-and-taken-names)
  (`tranche_filename_collisions`) decides whether to offer a number.
- **Track positions** (`album_choice_track_position_edition`,
  `album_choice_track_position_ambiguous`). A proposal dated as the original but proposed on an
  edition of a later year takes the earliest dated edition of the original year that lists the song
  (else the earliest that does), marked `track position from the original edition's tracklist v1`
  when it differs. When the album's original editions of that year number the song differently (by
  running order across discs), no position is proposed, marked `track_position_ambiguous: the
  original editions number the song differently; no track number v1`, and the write follows
  `album_change_track_numbers` (which clears the old numbers when the album changes).
  `library.track_totals.audit` lists track totals larger than the album for a values tranche.
- **Album frames** (`album_write_original_frames`). An Apply or Full Auto write that sets the album
  aligns exactly these frames, adding none and keeping a real sort name:
  - the original-date frames a file has take the album date (the year for a year frame): ID3 TDOR,
    TORY and TXXX originalyear / ORIGINALDATE; MP4 freeform; Vorbis ORIGINALDATE / ORIGINALYEAR;
  - the compilation flag goes: TCMP, TXXX compilation, cpil, COMPILATION;
  - an album-artist sort naming Various Artists goes: TSO2, TXXX ALBUMARTISTSORT, soaa,
    ALBUMARTISTSORT.

  A Various Artists original keeps its compilation frames. The tag-preservation invariant manages
  exactly these frames for such a write; the preview and receipt list them (`album_frames`), and
  `library.stale_frames.audit` lists earlier writes still carrying them. Preserved byte for byte,
  these frames made Plex split albums (`year_differs`, `album_artist_tag_differs`). The rule acts
  at write time on every write route.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Dates](dates.md) · Next: [Covers](covers.md)
