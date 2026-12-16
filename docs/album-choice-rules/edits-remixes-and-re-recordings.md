# Edits, longer takes, remixes and re-recordings

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md) · Next: [Editions: bonus tracks, special, deluxe, regional and later editions](editions.md)

A file holds one recording, and that recording's own first release is its album: no rule moves a
file onto another recording's release. An edit is the exception that keeps its song's album.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| — | A radio or single edit takes its song's parent album once the song is proven on it. | `album_choice_edit_album` (`parent_album`) | `exact_version`: only an album that carries the edit itself. A catalog's proof of the song does not lift the later-edition rule, the accuracy engine treats the longer album recording as another version, so the edit's own releases (often its single) lead, and Full Auto leaves for Review a proposal research identified through the edit's own recording. |
| Longer take | A longer or unedited take first released later takes its own first release. | `album_choice_longer_take` (`own_first_release`) | `song_album`: the catalog album of the shorter take is proposed as if the file were its edit, marked `edit not released in the album's era`, for Review. |
| Ruled edition with another recording | An edition that another rule names must carry the file's recording; otherwise the file recording's own first release leads. | `album_choice_edition_recording` (`recording_first_release`) | `ruled_edition`: the edition the rule names is taken even when its track is another recording. |
| Radio edit on a collection | A radio edit is a recording of its own: the radio-edit collection rule takes the collection only when it carries the same edit. | `album_choice_radio_edit_recording` (`edit_first_release`) | `collection_any_take`: the act's collection is taken whatever take of the song it carries. |
| Radio edit of a collection's later track | A single's radio edit of a track that the act's own collection added only in a later edition takes the collection. | `album_choice_radio_edit_collection` (`collection`) | `single`: the radio edit keeps its single. |
| Soundtrack edit of a B-side | A soundtrack edit whose full take was first released as a B-side: the B-side single, its parent. | `album_choice_edit_b_side_parent` (`b_side_single`) | `soundtrack`: the soundtrack the edit's own recording first appeared on, as research ranks it. |
| Long version | A long version takes the compilation it first appeared on, or the single when it was released as one. | `album_choice_long_version` (`first_release`) | `research_order`: research's ranking stands. |
| Long version on an LP and a 12-inch | A long version on the act's same-year LP and on a 12-inch single "from the LP": the LP. | `album_choice_long_version_lp` (`lp`) | `twelve_inch`: the long-version rule decides: the single carrying the long version leads. |
| Soundtrack mix close to the album version | A soundtrack mix whose fingerprint is close to, but does not match, the album version: the album it is closest to. | `album_choice_near_match_mix` (`closest_album`) | `own_release`: the soundtrack or compilation the mix was released on keeps the lead. `review`: the album and the soundtrack are both proposed and marked for Review. |
| Closest album version titled a remix | The closest album version counts even when the album titles it a remix. | `album_choice_near_match_remix_title` (`closest_album`) | `not_remix`: a copy or album version titled as a remix (or on a remix album) is not taken as the closest album. |
| Remix album after a remix single | A remix album counts as the later album of a remix first released on a single. | `album_choice_remix_album` (`later_album`) | `single`: the remix keeps its single. |
| Re-release with a new mix | A re-release single that introduced a new mix keeps its own date. | `album_choice_new_mix_rerelease` (`own_date`) | `original_date`: the single group's first date, so the mix and the original single share one album and date in Plex. |
| Soundtrack original and its re-recording | A soundtrack original stays on the soundtrack; a later acoustic or live re-recording takes its own album. | `album_choice_soundtrack_rerecording` (`by_recording`) | `soundtrack`: both recordings take the soundtrack, the song's first release. `review`: the soundtrack and the re-recording's album are both proposed for Review. |
| — | The original that the tag year or a chart folder dates ranks ahead of a re-recording or a later release. | `album_choice_tag_year_original` (`original_first`) | `research_order`: research's ranking stands. |

A remix first released on the act's hits collection (`album_choice_collection_remix`) is under
[Hits collections](hits-and-compilations.md); a stereo copy of a
mono-era hit is under [Identity](identity.md).

**Examples.**

- The Doors "Light My Fire": the single edit takes the album "The Doors" (1967).
- Marvin Gaye "I Heard It Through the Grapevine" at 5:02: The Big Chill, where the long take first
  appeared, not In the Groove with its 3:16 take.
- Jet "Hey Kids": the 2003 B-side of the UK "Are You Gonna Be My Girl" single, not the US edition
  of Shine On, which carries a 2006 re-recording.
- Baz Luhrmann "Everybody's Free (To Wear Sunscreen)": the radio edit takes Something for
  Everybody, which carries the same edit. A radio edit whose act's collection carries only the
  album take keeps its single.
- Roxy Music "Lover": the single it was the B-side of, not the soundtrack that carried its edit.
- After the Fire "Der Kommissar (Long Version)": the LP ATF (1982-09), not the 12-inch single of
  1982-11. Without a same-year LP, a long version takes its single or its first compilation.
- Guns N' Roses "Knockin' on Heaven's Door": the Days of Thunder copy goes to Use Your Illusion II.
  Fuel "Won't Back Down" from the Daredevil soundtrack: Natural Selection.
- A club remix on a 12-inch single in May and on the act's remix album in October: the remix
  album, when a library copy's fingerprint confirms the mix.
- "Magic Carpet Ride", the Fatboy Slim mix: dated 1997, not 1995.
- Black Lab "Keep Myself Awake": the Buffy soundtrack for the original, Unplugged (2011) for the
  acoustic re-recording.

<details>
<summary>How research applies these rules</summary>

- **Edits** (`album_choice_edit_album`). An edit is proposed and written with the album the song
  comes from, its title, original date and album artist, like the full-length track. Full Auto
  may write it with its usual proof, an original-year store album track of the song counting
  whatever the edit's length. Under `parent_album` the accuracy engine keeps a longer studio
  recording in the file's version group. The setting is read at write time and bound into the Full
  Auto preview when not the default.
- **Longer takes** (`album_choice_longer_take`). A catalog album whose every listed track of the
  song is shorter than the file by more than `album_choice_version_tolerance_seconds`, while the
  file's own take (the fingerprint's recordings at the file's length) first came out more than a
  year later, is not its album. Only the take's own catalog answers date it, and only the take's
  own releases can precede its soundtrack debut. Its own first release is its earliest artist
  album, else its single, else its soundtrack or compilation original, marked `a longer take of the
  song takes its own first release v1`. Usual gates; a soundtrack or compilation original is
  Review.
- **Editions and recordings** (`album_choice_edition_recording`). The foreign-edition,
  special-edition and bonus-disc rules name an edition. That edition's track must name the file's
  recording: the fingerprint's MusicBrainz recording, else an opened recording of the file's length
  (within 3 % or 4 s). Otherwise the edition rule steps back and the file recording's earliest
  official release leads, a B-side single included, marked "the edition a rule names carries another
  recording; the file recording's own first release leads (rule: Ruled edition with another
  recording)", with `rule_conflict` evidence. The mark is informational: usual gates.
- **Radio edits** (`album_choice_radio_edit_collection`, `album_choice_radio_edit_recording`). The
  file is a radio edit when its title, file name or recording says radio edit, radio version,
  single edit or single version. When research's lead is the act's single and the act's own
  collection (an Album typed Compilation or titled as one) carries the song only on editions after
  its first release, the collection leads: `radio edit of a track the act's collection added in a
  later edition; the collection leads v1`. It is dated as `album_choice_later_main_edition_date`
  says (the collection's original date by default). Under the radio-edit recording rule only the
  collections that carry the file's own recording (by fingerprint, else by length) count; otherwise
  the single keeps the lead, with `rule_conflict` evidence in which the recording rules win over the
  collection rule. Usual gates.
- **B-side parents** (`album_choice_edit_b_side_parent`). The rule runs after the accuracy engine.
  When research's lead is a soundtrack or compilation original, a studio recording of the song by
  the act at least 10 s and 5 % longer than the file exists, and its first release is the act's
  single titled for another song, earlier than the soundtrack, that single leads (research's own
  proposal of it, else one built from the release), marked `an edit whose full take was first
  released as a B-side takes that single v1` (moderate: Review).
- **Long versions** (`album_choice_long_version`, `album_choice_long_version_lp`). A title or file
  name naming a long version (Long Version, Long Mix, Extended Version, 12" Version, Full Length
  Version) takes the earliest single carrying the long version's recordings, else the earliest
  compilation, marked `long version takes the release it first appeared on v1` (moderate: Review). A
  first release on an album leaves research's order. Under the LP rule, an act's Album dated in the
  12-inch single's year or earlier that carries the long version leads, marked "long version on the
  act's same-year LP and a 12-inch single from it; the LP leads (rule: Long version on an LP and a
  12-inch)" (informational: usual gates).
- **Near-match mixes** (`album_choice_near_match_mix`, `album_choice_near_match_remix_title`).
  Research's lead is a soundtrack or a Various Artists release. Research compares the file with the
  Library's copies of the song by the act on the act's own album, approved copies first, then
  other fingerprinted Library files. A copy whose stored fingerprint has a bit error over 0.15 and
  at most 0.30 against the file's, at a length within 8 %, is a near match, and the closest one
  names the album. With the windowed comparison on, a near match that is another recording or an
  edit is passed over.
  - Research's own proposal of that album leads, marked `soundtrack mix close to the album version;
    takes the album it is closest to v1`; the soundtrack stays an alternative in Review. Usual
    gates when research proves the album.
  - Without such a proposal, an approved copy's album is proposed as written (provider
    `library-copy`), marked `soundtrack mix close to the album version; the album or its own
    release for Review v1` (moderate), as under `review`.
  - The evidence `library_fingerprint_near_match` names the copy and the score, aligned and
    unaligned.
  - A closest version that the album titles a remix carries no other-version mark; it is marked "the
    album titles the closest version a remix; it still takes the soundtrack mix (rule: Closest album
    version titled a remix)".
- **Remix albums** (`album_choice_remix_album`). The file is a remix by its title, file name or
  recording; research's lead is the act's single; the same recording is on the act's later remix
  album (an Album with the Remix type or a remix-album title), under the singles settings.
  MusicBrainz can merge distinct mixes into one recording, so a Library copy on the remix album
  whose stored fingerprint does not match the file's keeps the single. A matching copy confirms the
  remix album: `remix first released on a single; the act's later remix album counts as the later
  album v1`. Without a copy the remix album is also marked `remix album's mix not confirmed by a
  library copy's fingerprint; Review confirms it v1` (moderate). Usual gates when a copy confirms;
  Review without one.
- **New mixes** (`album_choice_new_mix_rerelease`). A Single whose recording is a mix, and whose
  every release in the group came after the group's first release, is dated by that re-release,
  marked `a re-release single introduced this mix; dated by that re-release v1`. Usual gates.
- **Soundtrack re-recordings** (`album_choice_soundtrack_rerecording`). Among the opened recordings
  of the song and act, research finds originals (earliest official release a Soundtrack, no
  acoustic or live take) and later acoustic or live re-recordings on the act's own album or EP (a
  recording of version kind acoustic, live or re-recording, or one whose every official release is
  a Live album or is titled acoustic, unplugged or live). The fingerprint tells the takes apart when
  it names one and not the other; else the file's length, when it fits one (within 3 % or four
  seconds) and not the other.
  - the original: `soundtrack original stays on the soundtrack, not its later re-recording's album
    v1`;
  - the re-recording: `acoustic or live re-recording takes its own album, not the soundtrack
    original v1`, built from MusicBrainz when research lacks the album;
  - neither tells: every proposal of either is marked `soundtrack original or its acoustic or live
    re-recording; fingerprint and length cannot tell them apart v1` (moderate).

  Usual gates; Review when undecided and under `review`. Without the rule, *Soundtrack or
  compilation original* (`album_choice_va_original_later_album`) could give the original the
  re-recording's later album, and the soundtrack's earlier date could give the re-recording the
  soundtrack.
- **Tag-year originals** (`album_choice_tag_year_original`). When the tag year or a chart folder's
  year (the earlier of the two) dates the original, and the leading proposal, dated more than a year
  later, is a re-recording (an acoustic, a cappella, re-recorded, live, alternate or instrumental
  title or album, or research's other-version mark) or a reissue of an album another proposal has
  from that year, the earliest proposal of the same act that is no re-recording, is dated at most a
  year after that year and is not refuted by the fingerprint leads, first in Review too: `the
  original the tag year or chart folder dates ranked ahead of a re-recording or later release v1`.
  A later album of the act that is no re-recording (a duet's or a single's, decided by the
  album-choice rules) is never displaced, and a file whose title or name names a version is left
  alone.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md) · Next: [Editions: bonus tracks, special, deluxe, regional and later editions](editions.md)
