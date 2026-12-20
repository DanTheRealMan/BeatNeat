# Various Artists originals, soundtracks and cast albums

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Singles and their later albums](singles-and-their-later-albums.md) · Next: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md)

A song first released on a soundtrack or a multi-artist compilation keeps that release, with album
artist Various Artists, its date and its cover, until a regular artist album carries the song. An
artist's own greatest-hits album is no artist album, and the act's own compilation never counts as
a Various Artists original. These rules decide when a single or the artist's album comes first and
who a soundtrack belongs to.

## Originals and later artist albums

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Soundtrack or compilation original | A soundtrack or compilation original takes the first artist album that carried the song after it. | `album_choice_va_original_later_album` (`first_artist_album`) | `keep_va_original`: when every artist album that carries the song came after the soundtrack or compilation, the original ranks first with its own album artist, date and cover, and the artist album is offered below it. |
| Album edition after a soundtrack | When the act's album carries the song only on a later edition, that album edition takes the song after its soundtrack debut. | `album_choice_va_original_album_edition` (`album_edition`) | `original_editions_only`: only an album's original editions count, so the soundtrack or compilation stays the song's original, for Review. |
| Soundtrack song added on a reissue | A soundtrack song that the act's album added only on a reissue a year or more later keeps the soundtrack. | `album_choice_reissue_soundtrack_song` (`soundtrack`) | `reissue_album`: the album-edition rule decides: the album edition that added the song, with its own date. |

**Examples.**

- Berlin "Take My Breath Away" first came out on the Top Gun soundtrack (1986); the act's later
  album takes it.
- "Good Morning Beautiful" first came out on the Angel Eyes soundtrack; Steve Holy's album Blue
  Moon carries it only on its 2002 reissue, which takes the song. The act's own single came 90
  days or more after the soundtrack, so the reissue-soundtrack rule does not keep the soundtrack.
- Boyz II Men "End of the Road": the Boomerang soundtrack, not the 1993 reissue of
  Cooleyhighharmony.

<details>
<summary>How research applies these rules</summary>

- **The order of single and soundtrack** is decided by date: a soundtrack provably first ranks
  first and leads in Review too.
- **A later artist album** (`album_choice_va_original_later_album`) is proposed with its title,
  original date and the act as album artist, marked `song debuted on a soundtrack before this
  artist album v1`. That marker always holds it for Review, so Full Auto never writes it on its
  own. Without a later artist album the soundtrack or compilation is the album, marked `original
  release is a soundtrack or compilation v1`, also for Review. Under `keep_va_original` the
  original is marked `original soundtrack or compilation kept over a later artist album v1`.
- **The album edition** (`album_choice_va_original_album_edition`). A late-edition-only album is
  dated by its editions. The album edition that added the song after its soundtrack debut (within
  `album_choice_much_later_album_years`) is proposed with its own title and date, marked `song
  debuted on a soundtrack before this artist album v1` and `the act's album edition that added the
  song after its soundtrack debut v1`, without the bonus-track mark. Usual gates. Without this rule
  such a song gets no proposal at all: the late-edition rule keeps the reissue out, and the album's
  earlier group date counts as an earlier release, so the soundtrack is refused too.
- **A soundtrack song on a reissue** (`album_choice_reissue_soundtrack_song`). The soundtrack stays,
  marked "the act's album added the soundtrack song only on a later reissue; the soundtrack stays
  (rule: Soundtrack song added on a reissue)", unless the act's own single came 90 days or more
  after the soundtrack: a single that promotes the album hands the song to the album edition. Usual
  gates.
- **Full Auto** holds every soundtrack or compilation original for Review; the album-choice markers
  of this section hold their proposals too.

</details>

## Singles before and beside soundtracks

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| B-side before a soundtrack | A song the act first released only on a single or EP (a B-side), later on a Various Artists soundtrack and never on an artist album, takes the single. | `album_choice_b_side_before_soundtrack` (`artist_single`) | `soundtrack`: the later soundtrack or compilation is the album, with its own album artist (Various Artists, or the credit the soundtrack rules give), date and cover, for Review. |
| Lead single before its soundtrack | A lead single released before the soundtrack it promotes, even by days, and never on an artist album, takes the single. | `album_choice_lead_single_before_soundtrack` (`artist_single`) | `soundtrack`: a soundtrack of the single's year or the next ranks above the single as the song's album, with its own album artist, date and cover, for Review. |
| Single and soundtrack the same day | A single and a soundtrack of the same day: the single. | `album_choice_same_day_single_soundtrack` (`artist_single`) | `soundtrack`: the soundtrack leads as the song's original release. `review`: both are offered, the soundtrack first, each marked as unorderable, so a reviewer decides. |
| Single and soundtrack the day cannot order | A single and a soundtrack that the day cannot order (a month tie): the soundtrack. | `album_choice_unordered_single_soundtrack` (`soundtrack`) | `review`: both are offered, the soundtrack first, each marked as unorderable. |
| Single in a composer soundtrack's month | A single released the same month as its composer-credited soundtrack: the single. | `album_choice_same_month_composer_soundtrack` (`single`) | `soundtrack`: the unordered single/soundtrack rule decides: the soundtrack, album artist its composer. `review`: both wait for Review. |
| Single before a soundtrack of edits | A single shortly before a soundtrack that carried only edits: the full version takes the single. | `album_choice_soundtrack_edit_single` (`single`) | `soundtrack`: the month tie gives the soundtrack. |
| Single and VA compilation, unorderable | A single and a Various Artists compilation that the date cannot order: the single. | `album_choice_unordered_single_compilation` (`single`) | `compilation`: the compilation stays the song's original unless the single provably came first. `review`: both are offered and marked for Review. |

**Examples.**

- Weezer "Susanne": the "Buddy Holly" single it was the B-side of, not the Mallrats soundtrack.
  Foo Fighters "Have a Cigar": the "Learn to Fly" single, not the Mission: Impossible 2 soundtrack.
- Taylor Swift "Crazier": the single, released days before Hannah Montana: The Movie.
- Ice-T "Colors": the single and the soundtrack both came out on 1988-04-26: the single.
- Michael McDonald "Sweet Freedom": the single and the Running Scared soundtrack share a month:
  the soundtrack.
- Blondie "Call Me": the February 1980 single, not the American Gigolo soundtrack credited to its
  composer.
- Melanie B "Word Up": the single, not the edit on the Austin Powers soundtrack.
- The Pussycat Dolls "Santa Baby": the "Stickwitu" single, not the compilation Sweet Tracks 2005.

<details>
<summary>How research applies these rules</summary>

- **Ordering by date.** A single and a soundtrack compare at the precision both dates share, the
  day included. Two full dates of one day are the same day (the same-day rule). A month tie is
  unordered: the unordered single/soundtrack rule gives the soundtrack. A tie at the year only stays
  held: both are marked `the single and the soundtrack cannot be ordered by date v1` (moderate), and
  a soundtrack known only from the file's tags is not ordered.
- **B-sides** (`album_choice_b_side_before_soundtrack`). The earliest such single is the album, with
  its title, date and sleeve and the act as album artist, marked `song is another side of the
  act's single, released before the soundtrack v1` (moderate: Review). It covers a B-side of the
  act's own single that later appears on a soundtrack.
- **Lead singles** (`album_choice_lead_single_before_soundtrack`). The single is the album, marked
  `the act's single came out before the soundtrack v1`, and the soundtrack is not the song's album.
  Full Auto applies the single-only rules: automatic up to
  `full_auto_single_only_automatic_last_year`, else Review; an unordered pair is Review.
- **The same day** (`album_choice_same_day_single_soundtrack`). The single is the album like the
  lead single, marked `the act's single and the soundtrack came out the same day v1`. Under
  `soundtrack` the soundtrack leads, marked `the soundtrack and the act's single came out the same
  day; the soundtrack counts first v1` (on a soundtrack original, itself Review). The single
  follows the single-only rules.
- **A month tie** (`album_choice_unordered_single_soundtrack`). The soundtrack leads as the song's
  original, marked `the single and the soundtrack cannot be ordered by the day; the soundtrack
  counts first v1` (Review, as a soundtrack original).
- **A composer's soundtrack in the single's month** (`album_choice_same_month_composer_soundtrack`).
  The single leads, marked "the act's single came out the same month as its composer-credited
  soundtrack; the single leads (rule: Single in a composer soundtrack's month)"; the soundtrack is
  not proposed first. Under `review` the tie waits for Review.
- **Soundtracks of edits** (`album_choice_soundtrack_edit_single`). When every soundtrack recording
  of the song by the act is at least 10 s and 5 % shorter than the file, the month tie becomes the
  lead-single case: the single is first in Review too, marked `the soundtrack carried only edits;
  the full version takes the single before it v1`. Full Auto decides it as a lead single.
- **Various Artists compilations** (`album_choice_unordered_single_compilation`). The
  unordered single/soundtrack rule does not extend to multi-artist compilations. The act's singles
  dated like the compilation debut, at the shared precision, count as earlier (not against a
  soundtrack or a concept album), marked `the single and a Various Artists compilation cannot be
  ordered by date; the single counts first v1`. A single titled for another song is the B-side
  rule's case, so the proposal waits for Review by the B-side mark. Under `review` both are
  offered, marked `the single and a Various Artists compilation cannot be ordered by date; Review
  decides v1` (moderate).

</details>

## Who a soundtrack belongs to

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Soundtrack credited to the artist | A soundtrack credited to one artist who performs its songs is that artist's album. | `album_choice_artist_soundtrack` (`artist_album`) | `soundtrack`: the soundtrack is a soundtrack original like any other; a later studio album of the act takes the song (held as a soundtrack debut), and without one the soundtrack is proposed for Review. |
| Archival score album | A decades-later archival score album credited to the artist does not replace the original soundtrack. | `album_choice_archival_score` (`keep_original_soundtrack`) | `artist_album`: the later score album counts like any soundtrack credited to the act and takes the song as a later artist album after a soundtrack debut, with the act as album artist. |
| Archival score album | ... the years that make a score album archival. | `album_choice_archival_score_years` (`10`, 1-60 years) | Fewer years: even a score album a few years after the soundtrack is archival. More years: only much later score albums are; one within that many years counts as the act's album. |
| Soundtrack credited to composers | Cast albums and film musicals that MusicBrainz credits to their composers keep album artist Various Artists. | `album_choice_composer_soundtrack_artist` (`various_artists`) | `release_credit`: the release's own credit is the album artist whatever kind of soundtrack it is (a cast album takes its composers, a film soundtrack its composer or composers), and the film-composer rule no longer matters. |
| Studio-cast album | A studio-cast album: Various Artists. | `album_choice_studio_cast_album` (`various_artists`) | `release_credit`: the album's own credit (the singers). |
| Concept albums | Concept albums stay Various Artists, like cast albums. | `album_choice_concept_album` (`various_artists`) | `release_credit`: the same, with the album's credit ("Benny Andersson, Tim Rice & Björn Ulvaeus") as album artist. `not_counted`: another act's album that does not count; its songs take their singles or nothing. |
| Film soundtrack by one composer | A film soundtrack credited to one composer or one music-director act takes the composer as album artist. | `album_choice_film_composer_soundtrack_artist` (`composer`) | `various_artists`: every soundtrack credited to someone other than the song's singer takes album artist Various Artists (the cast-album rule). |
| Title song on a composer's soundtrack | A pop title song on a film soundtrack credited to the score's composer: Various Artists. | `album_choice_title_song_soundtrack` (`various_artists`) | `composer`: the film-composer rule's composer for every song of the soundtrack. |
| Soundtrack credited to several names | A soundtrack credited to several names is Various Artists. | `album_choice_several_name_soundtrack_artist` (`various_artists`) | `joint_credit`: the whole credit is the album artist; the album, date and cover are the same. |
| Soundtrack of a singer and a composer | A soundtrack split between one singer's songs and one composer's score: each track's own act. | `album_choice_split_soundtrack` (`singer_and_composer`) | `various_artists`: two names are several names, so the album artist is Various Artists, for Review. |
| Soundtrack credited to an artist and Various Artists | A soundtrack that MusicBrainz lists under both Various Artists and a lead artist is that artist's album for her songs. | `album_choice_mixed_credit_soundtrack` (`lead_artist_album`) | `various_artists`: a Various Artists soundtrack for every song, the act's included; the usual soundtrack rules apply to her songs. |
| Various Artists soundtrack's lead act | A soundtrack credited only to Various Artists is its lead act's album for the lead act's songs. | `album_choice_va_soundtrack_lead_act` (`lead_act_album`) | `various_artists`: a Various Artists original for every song; no track credits are read. |
| Score cue on a song soundtrack | A score cue first released on a Various Artists song soundtrack keeps it over the composer's later score album. | `album_choice_score_cue_soundtrack` (`va_soundtrack`) | `score_album`: the composer's score album counts as the composer's later artist album and takes the cue. |
| BBC recording first on a soundtrack | An archival BBC recording first on a Various Artists soundtrack takes the act's BBC Sessions album when it comes within a year, else the soundtrack. | `album_choice_bbc_session_soundtrack` (`bbc_album_within_year`) | `soundtrack`: the soundtrack keeps the lead, as research ranks it. `bbc_album`: the BBC album leads however late it came out. |

**Examples.**

- Aimee Mann: the Magnolia soundtrack (1999) is her album, album artist Aimee Mann.
- Harold Faltermeyer's 2024 Top Gun score album does not replace the 1986 soundtrack. Alan
  Silvestri's 2009 Back to the Future score came 24 years after the 1985 soundtrack.
- South Pacific and Mary Poppins: Various Artists. "Bali Ha'i" on a South Pacific studio cast
  album: Various Artists. Chess (1984) and Jesus Christ Superstar (1970): Various Artists.
- James and the Giant Peach: Randy Newman. Kuch Kuch Hota Hai: Jatin-Lalit.
- Shirley Bassey "Goldfinger": the soundtrack, album artist Various Artists, not John Barry.
- The Last Emperor (Ryuichi Sakamoto, David Byrne, Cong Su): Various Artists.
- The Electric Horseman: Willie Nelson for his songs, Dave Grusin for the score.
- The Bodyguard: Whitney Houston for her songs; the other singers' songs stay Various Artists.
- La Bamba: Los Lobos for their songs; Buster: Phil Collins.
- A composer's cue on a film's Various Artists song soundtrack, a year later on his own score
  album: the song soundtrack.
- A BBC session take on a March soundtrack and the band's BBC Sessions album in November: the BBC
  album.
- Snow White: four composers who do not perform their songs fall under the cast-album rule (they
  are credited to others than the song's artist), so they are Various Artists by default either
  way; an instrumental cue that MusicBrainz credits to its composers falls under the several-names
  rule.

<details>
<summary>How research applies these rules</summary>

- **Artist soundtracks** (`album_choice_artist_soundtrack`). The soundtrack ranks as the act's
  album, with its soundtrack title and date and the act as album artist, marked `soundtrack
  credited to the artist counts as the artist's album v1`. Its soundtrack title counts as its own
  title, not as a compilation title. Full Auto writes it like any proven album, with the artist as
  album artist; a title naming a soundtrack is still held by the compilation-title check.
- **Archival scores** (`album_choice_archival_score`). A soundtrack of the artist issued the
  archival years or more after another official soundtrack of the song is not the artist's album;
  the kept soundtrack is marked `a much later score album does not replace the original soundtrack
  v1` (on a Various Artists original, itself Review).
- **Telling a film from a stage show** (the cast-album and film-composer rules). Research reads
  MusicBrainz's credit names and join phrases, the release-group type and its titles: "Original
  Broadway Cast", "the Musical" and similar mark a stage show; "Motion Picture", "Original Score",
  "OST" and similar mark a film.
  - one name and a film: the composer, marked `film soundtrack credited to one composer v1`;
  - one name and no film or stage cue: the composer, also marked `soundtrack may be a film's or a
    stage show's v1` (moderate);
  - a stage show: Various Artists, marked `stage cast album credited to its composer v1`;
  - credit names unknown (an old cache's "Menken & Ashman"): Various Artists, marked `soundtrack
    credit may name one act or several v1` (moderate).

  A Various Artists group whose every dated edition credits the same single other name counts as
  that name's (Aladdin: Alan Menken). Every soundtrack original waits for Review either way; the
  unverified marks are moderate.
- **Studio casts** (`album_choice_studio_cast_album`). A cast recording is told by its group's
  titles and disambiguations (studio cast, original cast, cast recording, Broadway). In the
  artist-album path its album artist is Various Artists, marked `studio cast album; album artist
  Various Artists v1`. It is automatic.
- **Concept albums** (`album_choice_concept_album`). A concept album is an official Album without
  disfavoured types, credited to two or more names that are not the performer, or to one name with
  a title naming the work. It becomes a Various Artists original, ordered against a single like a
  soundtrack, with album artist Various Artists or its credit, marked `concept album credited to
  its writers, kept like a cast album v1` (on a Various Artists original, itself Review).
- **Title songs** (`album_choice_title_song_soundtrack`). A title song's title names the film the
  soundtrack is named for, or the soundtrack is a James Bond film's, and the performer released the
  recording under its own name. Its album artist is Various Artists, marked `title song by another
  performer on a soundtrack credited to its composer; album artist Various Artists v1`. A film
  musical's songs sung only on the soundtrack stay the film-composer rule's (Kuch Kuch Hota Hai).
  Full Auto decides it as a Various Artists original.
- **Several names** (`album_choice_several_name_soundtrack_artist`). Research reads MusicBrainz's
  credit names (`artist_credit_names`) or, for an older cache entry, an explicit list after the
  performer's name. A soundtrack credited exactly like a recording that names several artists
  ("Alan Menken & David Zippel") is credited to several names, not to one performer. Album, date
  and cover stay the soundtrack's, for Review like every soundtrack original.
- **Split soundtracks** (`album_choice_split_soundtrack`). A soundtrack credited to exactly two
  names, the song's own act one of them, takes the track's own act: the singer for his songs, the
  composer for the score tracks, marked `soundtrack split between a singer's songs and a composer's
  score v1` (on a soundtrack original, itself Review). Three names or more stay several names;
  unknown credit names are never judged.
- **Mixed credits** (`album_choice_mixed_credit_soundtrack`). The act's songs take the soundtrack
  as her album, with its title and date and the act as album artist, marked `soundtrack credited to
  the artist and to Various Artists counts as the artist's album v1`, which always holds it for
  Review. Without the rule the album artist would depend on which edition sorts first, and the lead
  single would usually win.
- **Lead acts** (`album_choice_va_soundtrack_lead_act`). Research reads the track credits of the
  soundtrack's earliest release (cached as `release-track-credits:v1:<id>`, at most two lookups a
  track). The lead act is the act on the most tracks: at least two and a quarter of them, and more
  than any other act. For its songs the soundtrack ranks as the act's album, album artist the act,
  marked `soundtrack credited to Various Artists counts as its lead act's album v1` (moderate:
  Review). The mixed-credit rule does not cover such a soundtrack, because it needs the artist on
  some releases.
- **Score cues** (`album_choice_score_cue_soundtrack`). When research's lead is a soundtrack
  credited to the recording's act, and the same recording is on an earlier Various Artists
  soundtrack of the same film (or the lead is titled as a score), the song soundtrack leads with
  album artist Various Artists, marked `score cue first on a Various Artists song soundtrack; the
  composer's later score album does not replace it v1`. The archival-score rule's alternative takes
  effect for a score cue only with `score_album`. Usual gates; the Various Artists original review
  rules apply.
- **BBC recordings** (`album_choice_bbc_session_soundtrack`). When research's lead is a Various
  Artists soundtrack and the same recording is on the act's BBC album (BBC, Beeb, Peel Sessions,
  Radio 1 Sessions or Maida Vale in the title), a BBC album within a year (365 days for full dates,
  12 months, or one calendar year when only years are known) leads: `archival BBC recording; the
  act's BBC Sessions album within a year of the soundtrack leads v1`. A later BBC album leaves the
  soundtrack, marked `archival BBC recording; the act's BBC album came more than a year after the
  soundtrack, which stays v1`. Usual gates.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Singles and their later albums](singles-and-their-later-albums.md) · Next: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md)
