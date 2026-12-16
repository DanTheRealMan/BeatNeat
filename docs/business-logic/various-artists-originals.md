# Various Artists originals, soundtracks and cast albums

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Singles and their later albums](singles-and-their-later-albums.md) · Next: [Editions: bonus tracks, special, deluxe and later editions](editions.md)

A song first released on a soundtrack or multi-artist compilation takes that release, with album
artist Various Artists, until the act releases it on an artist album; then the first artist album
is proposed and the soundtrack debut is marked. Rules decide which release leads when a single and
a soundtrack come out close together, and whose album a soundtrack is. See
[Various Artists originals, soundtracks and cast
albums](../album-choice-rules/various-artists-originals.md#various-artists-originals-soundtracks-and-cast-albums).

How research finds and orders a Various Artists original:

- A year-only Various Artists date sorts after the dated releases of that year, and a soundtrack
  wins a tie with a same-date compilation.
- The debut is found also when it sits on another MusicBrainz recording of the song that research
  did not open (each search result carries its earliest official soundtrack album; cache
  `recording-search:normalized-v4`), or in the file's own tags (a soundtrack title dated no later
  than the album).
- Dates compare at the precision both share, the album's MusicBrainz release-group date restoring
  a reduced written date; a tie goes to the soundtrack.
- A candidate without an album artist whose release is a soundtrack or compilation credited to
  Various Artists writes Various Artists, never the performer (*Animal House*).

**Originals and later artist albums.**

| Situation | Default | Setting |
|---|---|---|
| A soundtrack or compilation original the act later released on an artist album | The first artist album | [`album_choice_va_original_later_album`](settings/albums.md#setting-album-choice-va-original-later-album) |
| The act's album edition that added the song after its soundtrack debut | Its first artist album, with the edition's title and date (Good Morning Beautiful: Steve Holy's "Blue Moon") | [`album_choice_va_original_album_edition`](settings/albums.md#setting-album-choice-va-original-album-edition) |
| A Various Artists soundtrack song the act's album added only on a reissue a year or more later (Boyz II Men "End of the Road") | The soundtrack, unless the act's own single came out three months or more after the soundtrack: then the album edition rule above applies ("Good Morning Beautiful") | [`album_choice_reissue_soundtrack_song`](settings/albums.md#setting-album-choice-reissue-soundtrack-song) |
| A score cue first on a Various Artists song soundtrack, later on the composer's score album | The Various Artists soundtrack | [`album_choice_score_cue_soundtrack`](settings/albums.md#setting-album-choice-score-cue-soundtrack) |
| An archival BBC recording first on a Various Artists soundtrack | The act's BBC Sessions album when it came out within a year of the soundtrack, else the soundtrack | [`album_choice_bbc_session_soundtrack`](settings/albums.md#setting-album-choice-bbc-session-soundtrack) |
| A decades-later archival score of the artist | The original soundtrack stays | [`album_choice_archival_score`](settings/albums.md#setting-album-choice-archival-score), [`album_choice_archival_score_years`](settings/albums.md#setting-album-choice-archival-score-years) (10) |

A song a later artist album carries only on a foreign edition, and a soundtrack original the act
re-recorded later, are in [editions](editions.md) and
[re-recordings](edits-remixes-and-re-recordings.md).

**Singles before and beside soundtracks.**

| Situation | Default | Setting |
|---|---|---|
| A lead single days before its soundtrack, never on an album | The single | [`album_choice_lead_single_before_soundtrack`](settings/albums.md#setting-album-choice-lead-single-before-soundtrack) |
| A B-side single before a soundtrack, never on an album; also a B-side of the act's own single later on a Various Artists soundtrack ("Have a Cigar": *Learn to Fly*) | The single, for Review | [`album_choice_b_side_before_soundtrack`](settings/albums.md#setting-album-choice-b-side-before-soundtrack) |
| The act's single and the soundtrack came out the same day (two full dates) | The single counts first (Ice-T "Colors"); a month or year tie stays for Review | [`album_choice_same_day_single_soundtrack`](settings/albums.md#setting-album-choice-same-day-single-soundtrack) |
| A single and a soundtrack the day cannot order | The soundtrack, for Review (Sweet Freedom: *Running Scared*) | [`album_choice_unordered_single_soundtrack`](settings/albums.md#setting-album-choice-unordered-single-soundtrack) |
| A single and a multi-artist Various Artists compilation the dates cannot order | The single: the unordered-soundtrack rule covers soundtracks only ("Santa Baby") | [`album_choice_unordered_single_compilation`](settings/albums-compilations.md#setting-album-choice-unordered-single-compilation) |
| A single released the same month as its composer-credited soundtrack (Blondie "Call Me", *American Gigolo*) | The single | [`album_choice_same_month_composer_soundtrack`](settings/albums.md#setting-album-choice-same-month-composer-soundtrack) |
| A single shortly before a soundtrack that carried only edits | The full version takes the single (Melanie B "Word Up") | [`album_choice_soundtrack_edit_single`](settings/albums.md#setting-album-choice-soundtrack-edit-single) |

**Whose album a soundtrack is.**

| Situation | Default | Setting |
|---|---|---|
| A soundtrack credited to the one artist who performs it | The artist's album (Full Auto writes it like a studio album) | [`album_choice_artist_soundtrack`](settings/albums.md#setting-album-choice-artist-soundtrack) |
| A cast album credited to its composers | Various Artists | [`album_choice_composer_soundtrack_artist`](settings/albums.md#setting-album-choice-composer-soundtrack-artist) |
| A soundtrack credited to several names | Various Artists | [`album_choice_several_name_soundtrack_artist`](settings/albums.md#setting-album-choice-several-name-soundtrack-artist) |
| A soundtrack credited to an artist and to Various Artists | Her album for her songs, for Review | [`album_choice_mixed_credit_soundtrack`](settings/albums.md#setting-album-choice-mixed-credit-soundtrack) |
| A film soundtrack credited to one composer or one music-director act | The composer as album artist, for Review; cast albums and several names stay Various Artists | [`album_choice_film_composer_soundtrack_artist`](settings/albums.md#setting-album-choice-film-composer-soundtrack-artist) |
| A soundtrack credited to one singer and one composer | Each track's own act is album artist (*The Electric Horseman*: Willie Nelson, Dave Grusin) | [`album_choice_split_soundtrack`](settings/albums.md#setting-album-choice-split-soundtrack) |
| A soundtrack MusicBrainz credits only to Various Artists | Its lead act's album for that act's songs, for Review (*Buster*, *Two of a Kind*, *La Bamba*) | [`album_choice_va_soundtrack_lead_act`](settings/albums.md#setting-album-choice-va-soundtrack-lead-act) |
| A concept album credited to its writers (*Chess*, *Jesus Christ Superstar* 1970) | The song's original under Various Artists, like a cast album | [`album_choice_concept_album`](settings/albums.md#setting-album-choice-concept-album) |
| A pop title song on a composer's film soundtrack (the James Bond songs) | The soundtrack, album artist Various Artists | [`album_choice_title_song_soundtrack`](settings/albums.md#setting-album-choice-title-song-soundtrack) |
| A studio-cast album ("Bali Ha'i") | Album artist Various Artists | [`album_choice_studio_cast_album`](settings/albums.md#setting-album-choice-studio-cast-album) |

A charity ensemble keeps album artist Various Artists
([credits](credits.md)).

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Singles and their later albums](singles-and-their-later-albums.md) · Next: [Editions: bonus tracks, special, deluxe and later editions](editions.md)
