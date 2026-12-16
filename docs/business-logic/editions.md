# Editions: bonus tracks, special, deluxe and later editions

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md) · Next: [Hits and career collections](hits-and-career-collections.md)

Inside the album the rules chose, a song may sit only on some editions. A bonus track of some
editions does not make that album the song's original, and a song that exists only on an edition
takes that edition. See
[Editions](../album-choice-rules/editions.md#editions-bonus-tracks-special-deluxe-regional-and-later-editions).

| Situation | Default | Setting |
|---|---|---|
| A song the album carries only as a bonus track of some editions, or only on a later edition | Does not count: the original soundtrack or the other album leads | [`album_choice_bonus_track_album`](settings/albums.md#setting-album-choice-bonus-track-album), [`album_choice_late_edition_years`](settings/albums-compilations.md#setting-album-choice-late-edition-years) (1) |
| A song whose only original release is a bonus, deluxe, special or later edition of an album, or of the act's own collection | That edition, with its own title and date when it came later than the album (*The Lion King* "The Morning Report": the 2003 Special Edition) | [`album_choice_edition_only_release`](settings/albums-compilations.md#setting-album-choice-edition-only-release) |
| A take released only on a hits collection's bonus disc | That edition, disc number included (Crowded House live "Don't Dream It's Over": *Recurring Dream*, UK edition, disc 2) | [`album_choice_hits_bonus_disc`](settings/albums-compilations.md#setting-album-choice-hits-bonus-disc) |
| A B-side first sold on a special edition's bonus disc, later on a B-sides collection | The special edition, its disc and track (Moby "Whispering Wind") | [`album_choice_bonus_disc_b_side`](settings/albums.md#setting-album-choice-bonus-disc-b-side) |
| A soundtrack or compilation song a later artist album carries only on a foreign edition | That foreign edition, over the Various Artists original (Jet "Hey Kids": the US edition of *Shine On*) | [`album_choice_foreign_edition_album`](settings/albums-compilations.md#setting-album-choice-foreign-edition-album) |
| An edition one of these rules names carries another recording than the file (Jet "Hey Kids": *Shine On*'s US edition carries the 2006 re-recording) | The file recording's own first release (the 2003 B-side of the UK "Are You Gonna Be My Girl" single): the longer-take rule beats the edition | [`album_choice_edition_recording`](settings/albums-compilations.md#setting-album-choice-edition-recording) |
| A song added only on a later main edition of an album | The original album's title and date (*NSYNC, 1997-05-30, for the 1998 US edition's song) | [`album_choice_later_main_edition_date`](settings/albums-compilations.md#setting-album-choice-later-main-edition-date) |
| The act's albums of two countries in one year | The act's original country's (Herman's Hermits: the UK LP) | [`album_choice_debut_edition_country`](settings/albums-compilations.md#setting-album-choice-debut-edition-country) |
| An outtake first released on an album's remaster (Robin Trower "Day of the Eagle (outtake 2)") | The album with its original date, no bonus-track demotion; in duplicate quality a remaster wins a measured tie, before the location | [`album_choice_remaster_outtake_date`](settings/albums-compilations.md#setting-album-choice-remaster-outtake-date), [`duplicate_copies_quality_remaster`](settings/duplicates.md#setting-duplicate-copies-quality-remaster) |

The hits-bonus-disc rule waits for Review when the edition-only or bonus-track rule asks for it,
and the foreign-edition rule steps back while Various Artists originals are kept
([rule conflicts](rule-conflicts-and-precedence.md)). A much later album that carries the song only on a later
disc is a guard of its own ([much later bonus discs](earlier-and-later-albums.md#reused-proposals-and-bonus-discs)).

<a id="bonus-tracks-standard-edition"></a>

## How research recognises a bonus track

*song is a bonus track on some first-year editions v1* (`BONUS_EDITION_TRACK_MARKER`) holds a
proposal for Review: the song may be a regional or format bonus track rather than an album track,
and it is never written automatically. Research decides it from the album's standard edition
(`_is_bonus_edition_track`, from the same cached edition browse; no request is added; resolver
`23-standard-edition-bonus`).

One first-year edition without the song is not enough. That edition may be a VHS of the long-form
video, the second disc of a double album issued alone, a Spanish listing, a combined track
("Holiday / Boulevard of Broken Dreams", "Two Hearts / [incidental music]"), an alternate title
("Get It On" on the UK *Electric Warrior*) or an annotated one ("Jamaica Farewell (Based On
Traditional Aire)"). A video, a translated or partial listing, a combined track, an alternate or
annotated title and another programme under the same album therefore never make a bonus track.

| Step | Rule |
|---|---|
| Editions | Official editions with four or more tracks (the browse excludes promotions, bootlegs and pseudo-releases); the first year is the earliest dated year |
| Carries the song | By the proposal's recording, or a title key: the whole title; each part of a combined (" / ") or two-language (" = ") title; the title without a leading bracketed part ("(They Long to Be) Close to You"), a remaster or mono note, a credit note ("feat.", "from", "aka"), or, for a tracklist title, any annotation that is not a version; a trailing alternate title of two or more words ("Get It On"). A version qualifier ("[radio version]", "(remix)", "(rehearsal)" on the song itself) is another recording |
| Joined later | No first-year edition carries the song, a later edition does: a bonus track (*The Lion King*'s "The Morning Report", added in 2003) |
| Earliest release | The first-year editions of the earliest date; when any is dated to the month or day, only those (a year-only date says nothing about the order within the year) |
| Standard edition's editions | First-year editions with the tracklist of an earliest one: one holds at least 75 % of the other's tracks (an edition with added tracks holds the standard one). A video, a translated listing or another programme under the same album (the US *Help!*) does not count |
| Verdict | An album track when more of those editions carry the song than lack it **and** more of the earliest ones do. Otherwise, a tie included, a bonus track |

<details>
<summary>Examples: album tracks, bonus tracks and a reused proposal</summary>

Album tracks, not bonus tracks: Harry Belafonte "Jamaica Farewell" (*Calypso*), T. Rex "Bang a
Gong (Get It On)" (*Electric Warrior*), Janet Jackson "Escapade" (*Rhythm Nation 1814*), The
Notorious B.I.G. "Hypnotize" (*Life After Death*), Bobby Brown "My Prerogative" (*Don't Be Cruel*),
Phil Collins "Two Hearts" (*Buster*) and Green Day "Boulevard of Broken Dreams" (*American Idiot*).

Still bonus tracks: XTC "Dear God" (*Skylarking*: most first-year editions have "Mermaid Smiled"
instead), Sean Paul "(When You Gonna) Give It Up to Me" (*Just Like You*: the earliest, UK
edition has only the radio version and the US edition lacks it), The Police "Murder by Numbers"
(*Synchronicity*: the LPs lack it, a tie).

UFO "Let It Roll" on *Covenant* (a 2000 live remake on the limited edition's second disc) is no
bonus track, since most first-year editions and the earliest carry that disc; it stays held by the
remake and much-later-album bonus-disc markers. A deluxe-only track whose deluxe editions outnumber
the standard ones on MusicBrainz, with a deluxe among the earliest, is not marked (Justin Bieber
"Someday at Christmas").

A proposal reused from an earlier run carries its saved markers. The release-position read decides
the bonus marker again and drops it (and a much-later-album bonus marker it implied, unless the
song sits on a later disc) when the standard edition carries the song.

</details>

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Various Artists originals, soundtracks and cast albums](various-artists-originals.md) · Next: [Hits and career collections](hits-and-career-collections.md)
