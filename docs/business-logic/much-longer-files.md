# Much longer files and the fingerprint's own recordings

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Dates and date precision](dates-and-date-precision.md) · Next: [Credits: album artist, duets, bands and spellings](credits.md)

Two guards protect against a proposal whose recording is not the file's: a file much longer than
the proposed recording is no edit of it, and the recordings the fingerprint names can reveal an
earlier album that research did not open.

<a id="much-longer-file"></a>

## Much longer files

An edit takes its parent album, but the edit rule only asks whether the act's same-title recording
has the file's length, not in which direction the file differs from the album take. Example: "Lou
Rawls - World Of Trouble-Copy(1).mp3" (441.6 s, tagged *The Legendary Lou Rawls*, 1992) could go
to *Black and Blue* (1963), whose recording 53252a8d is 191.5 s; its duration evidence says
*Material duration anomaly ... +250.2 s (130.7% longer)* and no fingerprint confirms it. Search had
also found the act's 442 s recording d9c69a11 (on *The Legendary Lou Rawls*), and the edit identity
would lend its 0.99 to the album recording, as if the file were an edit of it.

| Rule | Behaviour |
|---|---|
| The bound (`file_much_longer_than_recording`, `domain/duration.py`) | The file is more than `MUCH_LONGER_FILE_RATIO` (1.5) times as long as the proposal's recording, and the difference is a material anomaly (`max(12 s, 8 %)`). A shorter file (an edit) and an unknown length never count |
| Research (`_with_edit_identity`) | A proposal the file is that much longer than keeps its own, length-penalised identity score (0.62 for Lou Rawls, below Full Auto's 0.80 identity gate) and no *identity from the edit's own recording v1*. Journey "Journey From Eden" (44 % shorter than the album take) and an album version somewhat longer than a single take still take the matching recording's score and go to the parent album |
| Full Auto (`_full_auto_file_much_longer_than_recording`) | For saved research too: the Review row's comparison of the file (the decoded length where the header is unreliable) with the proposal's recording (`duration_local_seconds`, `duration_expected_seconds`) holds the release on every route (release hold `file_much_longer_than_recording`, never overridden by the catalog route), unless the fingerprint names the recording. Confident title, artist and composer fixes are still written with the album, date and cover kept; with nothing to write the hold is the outcome. A saved automatic approval of such a proposal is replayed with its release kept |

**Since 0.9.10** Full Auto leaves every song with a warning in Review to the person. A length that
differs materially from the proposed recording gives such a warning, in either direction. The song
then waits in Review, and Full Auto writes none of its values, not even a confident title. The rules
above still decide what research proposes, and what an approval may write.

**Why 1.5.** The bound comes from the data. Among strong Review rows with a measured length, the
files longer than the proposed recording are longer by a median of 0.4 %, 90 % of them by at most
1.7 % and 99 % by at most 10.6 %; only a handful exceed 1.4 times. An absolute bound would catch
album versions of long songs (+100 s at ×1.28).

<details>
<summary>Examples above and below the bound</summary>

Above 1.5 times: Lou Rawls (×2.31), Gov't Mule "John the Revelator" (415 s against *Dose*'s 229 s,
×1.81), Brian Auger "Happiness Is Just Around the Bend" (396 s, from *Closer to It!*, proposed for
1982's *Here and Now*, ×1.64), Van Halen "You Really Got Me" with "Eruption" in front (×1.64) and
a damaged file that decodes to four times the album track (×4.04, already refused by the audit).
The rule also holds catalog-route album writes such as Tommy James "I Think We're Alone Now"
(498.6 s against 130.6 s), REO Speedwagon "157 Riverside Avenue" (742.9 s against 240.0 s) and
Whitney Houston "I'm Your Baby Tonight" (468 s against 300 s).

Below the bound: Madness "Our House" (the 12" mix, ×1.48) and The Silencers "Scottish Rain"
(×1.34).

</details>

No resolver: the hold reads the saved Review rows, and the identity bound applies when research
runs again. Limitation: a medley or an extended mix less than half again as long as the recording
is decided by the existing rules (doubtful medley titles, remix sources, the catalog route's
album-version length).

<a id="fingerprint-album-witness"></a>

## The fingerprint's own recordings of the song

Deep Research opens at most three recordings the fingerprint names, the first in recording-ID order
that agree with the file. When those are compilation copies, the act's album on another recording of
the same audio stays closed. Example: "Jimi Hendrix - All Along The Watchtower-Copy(1).mp3" (240.1
s, from the 2007 compilation *Bacobens Rock Top 500*) could be proposed for "Hey Joe" (1975) on the
catalog route.

AcoustID identification found no original album (every Jimi Hendrix-credited recording the
fingerprint names sits on compilations) and handed the file to Deep Research, which opened three
compilation copies. Recording 44f896ea, which the fingerprint also names, is The Jimi Hendrix
Experience's on *Electric Ladyland* (1968-10-25); unopened and credited to the band, it would not
count as the act's album.

"Hey Joe" came from Discogs (master 610855, 1975); MusicBrainz types its group a4bf9b19 as an Album
without secondary types, which is why the classification accepts it, but the group has no date at
all and its only release (ee1c0704) is an undated bootleg, with no official edition. It is seven
years after the act's album that carries the fingerprint's own recording.

| Rule | Behaviour |
|---|---|
| A witness (`fingerprint_album_witness`, `identification_service.py`) | A recording the file's fingerprint names that carries the song's own title (case, diacritics, punctuation and "&"/"and" aside: AcoustID also names other songs, and "The Unforgiven" is no witness for "The Unforgiven II", nor "Song (Live)" for "Song"), credits the same act (`tags_name_another_act`'s same-act test: spelling, credit style, one credit's words inside the other's, so "The Jimi Hendrix Experience" for "Jimi Hendrix"), has a known length within the duration tolerance of the file's, and an artist album release (official, not a compilation, soundtrack, live, bootleg or various-artists release, `original_album_rank_bonus` 0.10 or more) that passes the original-album chronology. Its earliest such album is the witness |
| Deep Research (`_add_fingerprint_album_witnesses`) | After the same-length siblings, the fingerprint's recordings research did not open (its stored AcoustID matches on this fingerprint, best score first, at most 12) are read: those the fingerprint step read and those the MusicBrainz cache holds are free, at most `_MAXIMUM_FINGERPRINT_WITNESS_LOOKUPS` (4) are requested, until `_MAXIMUM_FINGERPRINT_ALBUM_WITNESSES` (2) witnesses are found. A witness that agrees with the file is opened as a fingerprint lead, so its album is proposed and the earlier-album guard ranks it first; one credited otherwise only marks a later album of the song (`_with_earlier_original_policy(..., fingerprint_witnesses=)`) |
| AcoustID identification (`_fingerprint_earlier_album`) | Each album proposal is checked against the other recordings it opened and, read from the cache only (`MusicBrainzGateway.cached_recording`, never a request), the fingerprint's next 10 unopened recordings: the lookups stop at the first high-confidence album, so an earlier album on another recording of the same audio could stay unread. A later album is marked and ranks below every unmarked proposal |
| The mark | *the act's earlier album carries the same song v1*: never strong, blocks the catalog route; Full Auto keeps the release |

<details>
<summary>Examples the witness corrects</summary>

Deep Research proposals: Art Pepper "Imagination" (a 1998 collection instead of 1957's *Art Pepper
Meets the Rhythm Section*), Mungo Jerry "In the Summertime" (1971 for the 1970 debut), Blue Öyster
Cult "Burnin' for You" (1994's re-recorded *Cult Classic* instead of *Fire of Unknown Origin*),
Louis Armstrong "What a Wonderful World" (1970's *Louis Armstrong and His Friends*), Pat Boone
"Ain't That a Shame" (1964 for 1956), Tito Puente "Hong Kong Mambo" (1994 for *Dance Mania*,
1958), Dean Martin "Jingle Bells" (2006 for 1966) and Godsmack "Whatever" (*Godsmack*, 1998, for
the self-released *All Wound Up…*, 1997).

AcoustID proposals, whose witnesses the identification run had usually never opened: America
"Sister Golden Hair" (*Here & Now*, 2006, for *Hearts*, 1975), Collective Soul "Shine" (1999 for
1993), Blue Cheer "Summertime Blues" (1985 for 1968), ABBA "Fernando".

</details>

No resolver: a saved run has no signal for it short of reading the provider cache, so a saved
proposal changes when research or identification runs again for another reason
(`library.deep_research` re-researches one on request). Limitations: a witness beyond the twelve
best fingerprint matches, or uncached and beyond the four requests, is not seen; an act album
MusicBrainz files under another artist (not a credit variant) is not the act's; "Hey Joe" alone
(without the fingerprint's own recording) is still proposed, since its group is typed Album.

**[How BeatNeat works](../business-logic.md) > [Deep Research and the original-release policy](../business-logic.md#deep-research-and-the-original-release-policy)** · Previous: [Dates and date precision](dates-and-date-precision.md) · Next: [Credits: album artist, duets, bands and spellings](credits.md)
