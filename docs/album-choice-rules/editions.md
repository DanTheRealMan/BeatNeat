# Editions: bonus tracks, special, deluxe, regional and later editions

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md) · Next: [Hits collections, compilations and B-sides collections](hits-and-compilations.md)

An album's first editions decide whether it carries a song. A song that only a later, bonus,
foreign or special edition added gets that edition, unless the rules below send it elsewhere.

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| Bonus-track album | An artist album that carries the song only as a bonus track of some editions does not count. | `album_choice_bonus_track_album` (`not_counted`) | `review`: the bonus-track album stays the leading proposal, with the album's title and date, and its marker holds it for Review; the edition-only rule does not apply. |
| Bonus-track album | ... nor does a later or regional edition that added the song: the years after the album's first release within which an edition still counts as the album. | `album_choice_late_edition_years` (`1`, 0-10 years) | `0`: only editions of the album's first year count. 2-10: editions up to that many years later count too. |
| Song only on an edition | A song whose only original release is a bonus, deluxe, special or later edition of an album, or of the act's own collection, takes that edition. | `album_choice_edition_only_release` (`edition`) | `review`: the bonus-track album keeps the album's first date and its bonus-track mark, so it waits for Review; a song only on a later edition gets no album proposal from it. |
| Song added on a later main edition | A song added only on a later main edition keeps the original album's date. | `album_choice_later_main_edition_date` (`original_album_date`) | `edition_date`: the edition-only rule gives the later edition's own title and date. |
| Hits collection's bonus disc | A take released only on a hits collection's bonus disc takes that edition, disc number included. | `album_choice_hits_bonus_disc` (`bonus_disc_edition`) | `research_order`: research's ranking stands; the disc number is the proposed release's. `review`: the bonus-disc edition is proposed and marked for Review. |
| B-side first on a bonus disc | A B-side first sold on a special edition's bonus disc, later on a B-sides collection: the special edition. | `album_choice_bonus_disc_b_side` (`special_edition`) | `b_sides_collection`: the B-sides collection keeps the lead, as research ranks it. |
| Song only on a foreign edition | A later artist album that carries the song only on a foreign edition: that edition, over the Various Artists original. | `album_choice_foreign_edition_album` (`foreign_edition`) | `keep_va_original`: the soundtrack or compilation keeps the lead, as the bonus-track rule gives a bonus-only album. |
| Outtake on a remaster | An outtake first released on an album's remaster takes the album with its original date. | `album_choice_remaster_outtake_date` (`original_album_date`) | `edition_date`: the edition-only rule's edition with its own date. |
| Albums of two countries | Albums of two countries in one year, such as the UK and US editions of a debut: the act's original country's. | `album_choice_debut_edition_country` (`original_country`) | `earliest_date`: the earliest dated album leads, whatever its country. `review`: both albums are marked for Review, and Full Auto holds them. |

**Examples.**

- Aaliyah "Try Again": the Romeo Must Die soundtrack, not the album that carries it as a bonus
  track.
- Pink Floyd "Arnold Layne" is only on the 2007 edition of The Piper at the Gates of Dawn: the 1967
  single stays the song's album.
- The Lion King "The Morning Report": the 2003 Special Edition.
- \*NSYNC: a song of the 1998 US edition keeps the album's date, "\*NSYNC" (1997-05-30), not
  1998-03-24.
- Crowded House, the live "Don't Dream It's Over": Recurring Dream, UK edition, disc 2.
- Moby "Whispering Wind": the special edition of Play, disc 2, not the later B-sides collection.
- Jet "Hey Kids": the US edition of Shine On carries the song, so it would take it over the
  soundtrack; that edition carries a 2006 re-recording, so the edition-recording rule gives the
  2003 B-side single instead.
- Robin Trower "Day of the Eagle (outtake 2)": Bridge of Sighs, dated 1974.
- Herman's Hermits: the UK album "Herman's Hermits", not the US "Introducing Herman's Hermits".

<details>
<summary>How research applies these rules</summary>

- **Bonus tracks** (`album_choice_bonus_track_album`). The bonus-track verdict reads the album's
  standard edition and most of its first-year editions.
  - When the bonus-track album would lead, another proposal of the same song that is no bonus
    track (an album or the act's single) moves above it; without one, the soundtrack or
    compilation the song first came out on leads, with album artist Various Artists (or its credit
    under the soundtrack rules), marked `the act's album carries the song only as a bonus track v1`,
    for Review. The album loses 0.35 confidence and ranks just below.
  - Under `review` the album keeps the lead with the mark
    `song is a bonus track on some first-year editions v1` and waits for Review.
  - For a single, an album that carries another recording of the song only on editions more than
    `album_choice_late_edition_years` after its first release, or only as a live, demo or remix
    version, does not count as an album of the song either.
- **Edition-only releases** (`album_choice_edition_only_release`). The rule runs when the
  bonus-track rule and the flagged-release order found nothing else of the song. The earliest
  official, dated edition of the album that carries a recording of the song is the album: with its
  own title and date when it came in a later year, or with the album's title and year when it came
  with the album (a first-year bonus edition). An act's album that carries the recording only on
  editions more than the late-edition years after its first release is proposed as that edition
  only as a last resort: when MusicBrainz's original-era tracklist of the album is known and does
  not list the song, in a second ranking pass that runs only when the first proposed nothing, and
  not when the act released the song before (the file's own compilation included).
  - It never applies to a recording the fingerprint does not name or another version, to a proposal
    with any other release flag, to an album whose original tracklist a catalog proves carries the
    song, to a duet partner's album, or when the act released the song elsewhere no later.
  - The proposal is marked `the song's only original release is the edition or collection that
    added it v1`, which replaces the bonus-track mark and holds it for Review: MusicBrainz may lack
    the single or B-side that came first. Without that hold, Roxy Music "Virginia Plain" (a 1972
    single that MusicBrainz links only to editions of the album Roxy Music) and Radiohead "Talk Show
    Host" (the B-side of "Street Spirit", on some editions of The Bends) would be written as album
    tracks.
  - The edition's title is MusicBrainz's release title.
- **Later main editions** (`album_choice_later_main_edition_date`). A main edition has the album's
  title (a regional parenthetical aside), no deluxe, special, anniversary, bonus, remaster or
  reissue word in its title or disambiguation, and came at most two years after the album's first
  release; a 2003 edition of the 1990 "Shake Your Money Maker" is no main edition and keeps the
  edition-only rule's own title and date. In the edition-only and late-edition passes a main
  edition takes the album's title and first date and keeps its own release id (its tracklist gives
  the song's position), marked `song added on a later main edition of the album; the album's
  original date is kept v1`, beside the edition-only rule's Review mark.
- **Bonus discs of hits collections** (`album_choice_hits_bonus_disc`). The lead is the act's own
  collection (a collection title, or the collection, hits-debut or hits-collection marks; not
  Various Artists), the song's recordings appear in the group's editions only on a disc after the
  first, and no other release of the song by the act is proposed.
  - The earliest such edition then leads with its own title, date, country, track and disc number
    and disc total, marked
    `take released only on a hits collection's bonus disc takes that edition and disc v1`; the
    bonus-track, later-album bonus and hits-collection marks it replaces are dropped.
  - Under `review`:
    `take released only on a hits collection's bonus disc; the edition for Review v1` (moderate).
  - The rule extends the edition-only rule and yields to its review: when
    `album_choice_edition_only_release` or `album_choice_bonus_track_album` is set to `review`, the
    bonus-disc edition waits for Review.
- **Special-edition bonus discs** (`album_choice_bonus_disc_b_side`). When research's lead is the
  act's collection (a B-sides or rarities title, a collection title, the collection or hits marks;
  not Various Artists) and the same recording was sold earlier on a disc after the first of an
  edition of another album of the act, that special edition leads with its title, date, disc and
  track, marked `B-side first sold on a special edition's bonus disc; that edition leads over the
  later B-sides collection v1`. The bonus-disc rule covers a take only on a hits collection's own
  bonus disc. Usual gates; Review when the proposal is built.
- **Foreign editions** (`album_choice_foreign_edition_album`). When research's lead is a Various
  Artists original kept over a bonus-only album, and every edition of that album carrying the song
  is of another country than the album's earliest editions, which lack it, the earliest such
  edition leads with its own release, date and position, marked `the act's later album carries the
  song only on a foreign edition; that edition is its album v1`; the bonus-track marks are dropped.
  A later edition of the original country is the album-edition rule's case
  (`album_choice_va_original_album_edition`). The rule steps back while *Soundtrack or compilation
  original* (`album_choice_va_original_later_album`) keeps Various Artists originals.
- **Remaster outtakes** (`album_choice_remaster_outtake_date`). The original album and its date,
  instead of the remaster's date and a bonus-track demotion, marked "outtake first released on the
  album's remaster; the original album's date (rule: Outtake on a remaster)".
- **The original country** (`album_choice_debut_edition_country`). After the guards, when the
  leading proposal is an album of the act and another album of the same song came out the same
  year, their earliest editions of two countries are compared. The act's country comes from
  MusicBrainz's artist lookup (its own country or its area's code; cached, and an older cache entry
  without it is read once more). The album of the act's country leads: `the album of the act's
  original country leads its other country's album of that year v1`. Without the act's country,
  or without an album of that country, research's order stands. Under `review`: `the act's albums
  of two countries cannot be ordered by date; Review decides v1` (moderate).
- **Built proposals.** When the demo-album, score-cue, BBC, remix-album, radio-edit collection,
  foreign-edition or special-edition rule names a release research did not propose, the proposal is
  built from MusicBrainz's release chronology, without a track position, and marked "proposal built
  from MusicBrainz release chronology for an album-choice rule; Review confirms it" (moderate). These
  are the words Review shows; the stored marker keeps its original wording.

</details>

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Edits, longer takes, remixes and re-recordings](edits-remixes-and-re-recordings.md) · Next: [Hits collections, compilations and B-sides collections](hits-and-compilations.md)
