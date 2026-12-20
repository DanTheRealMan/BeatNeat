"""Explanations of Settings > Naming: the edition, same-day, band and duet rules and their peers.

The library-curation rules for a song only on an edition, a single and a soundtrack of the same
day, an album much later than the single, a band's release of a singer's song, a duet without
the primary artist's album, a longer take, a remix on a collection, promotional releases, a
split soundtrack and repackaging EPs or budget LPs. Each is the default of a setting
(``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md). The classical
artist rule is ``credit_model_classical_artist`` (accuracy_evidence.py).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

# Shared sentences.
_RESEARCH = (
    "Deep Research reads it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches every "
    "track whose research is not settled under the new value; the default keeps the stamp. "
    "Saved research of an older research version is researched again only where this rule can "
    "change its result."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_edition_only_release": SettingDetails(
        decides=(
            "A song whose only original release is an edition that added it takes that edition as "
            "its album, titled and dated by it if it came a later year, or stays held for Review. "
            "Research recognises it after the bonus-track rule (Bonus-track album) found no other "
            "release of the song: the leading proposal is still marked song is a bonus track on "
            "some first-year editions, or the act's album carries the recording only on editions "
            "more than Later edition years after its first release while the album's original "
            "tracklist, read from MusicBrainz, does not list the song, the fingerprint names that "
            "recording, and research would otherwise propose nothing at all (a last resort: it "
            "never displaces the act's collection or a compilation research found). " + _RESEARCH
        ),
        options=(
            choice(
                "edition",
                "That edition, with its own date · Recommended",
                "The edition that added the song is its album. When it came out in a later year "
                "than the album and MusicBrainz's original-era tracklist of the album is known and "
                "does not list the song, the proposal takes that edition's own title and date (the "
                "earliest official, dated edition of the album carrying the song); when it came "
                "out the album's year (a first-year bonus edition) the album's title and year "
                "stay. The mark song is a bonus track on some first-year editions gives way to the "
                "song's only original release is the edition or collection that added it, and the "
                "proposal leads as the song's album. Full Auto still leaves it for Review: "
                "MusicBrainz may lack the single or B-side that came first. Only the song's only "
                "release is taken: never a recording the fingerprint does not name or another "
                "version, nor one with any other release mark (a remake, a collection of earlier "
                "recordings, a reissue, a soundtrack or compilation debut, the act's single), nor "
                "one a catalog places on the album's original tracklist (MusicBrainz's editions "
                "then only miss it), nor a duet partner's album, nor an edition when the act "
                "released the song elsewhere no later. A later edition whose album's original "
                "tracklist is unknown is not proposed: nothing then tells a bonus track from a "
                "remaster MusicBrainz links only to a reissue.",
            ),
            choice(
                "review",
                "Hold it for Review",
                "The bonus-track album keeps the album's first date and its bonus-track mark, so "
                "it waits for Review; a song only on a later edition gets no album proposal from "
                "it.",
            ),
        ),
        default=(
            "That edition, with its own date: the song first appeared on that edition, so it is "
            "the song's album."
        ),
        example=(
            'The Lion King "The Morning Report" was first released on the 2003 Special Edition '
            'of the 1994 soundtrack. With That edition it is proposed as "The Lion King (Special '
            'Edition Soundtrack)", 2003-09-30, album artist Various Artists (a soundtrack '
            'original, for Review); with Hold it for Review, as "The Lion King" soundtrack dated '
            '1994-05-31, held. MX-80 "Theme From Halloween", a bonus track of the 1996 US '
            'edition of the act\'s 1993 collection "Out of Control", is dated 1996-03-22 instead '
            'of 1993-11-29; Deftones "The Boy\'s Republic", a White Pony bonus track of 2000, '
            'keeps "White Pony" (2000).'
        ),
        interactions=(
            "The bonus-track rule (Bonus-track album) decides first: when another album, "
            "single or soundtrack of the song exists the bonus album does not count and this "
            "rule does not apply, and under its Review choice every bonus album stays held "
            "whatever this setting says. Later edition sets which editions are later "
            "editions. The act's own collection is proposed by the hits-collection rules (New "
            "song on a hits collection, New recording on a collection); this rule only dates "
            "it by the edition that added the song. " + _STAMP
        ),
        when_to_change=(
            "Choose Hold it for Review to look at every bonus-track song by hand, or for a library "
            "that files such songs under the parent album's original date."
        ),
        safety=_SAFE,
    ),
    "album_choice_same_day_single_soundtrack": SettingDetails(
        decides=(
            "For a title single and soundtrack that MusicBrainz dates to the same day, with no act "
            "album carrying the song, the single may be written automatically up to 1966, the "
            "soundtrack only after Review. The lead-single rule (Lead single before its "
            "soundtrack) already takes a single released before the soundtrack it promotes, even "
            "by days; this rule extends it to the same day. Dates equal only to the month or the "
            "year cannot be ordered: both are offered and wait for Review, whatever this setting "
            "says. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_single",
                "The artist's single · Recommended",
                "The act's single is the album, with its title, date and sleeve and the act "
                "as album artist, marked the act's single and the soundtrack came out the "
                "same day, and the soundtrack is not proposed. As a single no album carries "
                "it is written by Full Auto only up to Single-only song, automatic until "
                "(Single-only song, automatic until, 1966); a later one waits for Review.",
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The soundtrack leads as the song's original release, marked the soundtrack and "
                "the act's single came out the same day; the soundtrack counts first, with the "
                "album artist the soundtrack rules give it (Various Artists unless it is credited "
                "to the act); a soundtrack or compilation original always waits for Review.",
            ),
            choice(
                "review",
                "Both, for Review",
                "Both are offered, the soundtrack first, each marked the single and the soundtrack "
                "cannot be ordered by date, so a reviewer decides.",
            ),
        ),
        default=(
            "The artist's single: it extends the lead-single rule (Lead single before its "
            "soundtrack) to a single of the soundtrack's own day, so the act's own single "
            "stays the song's first release."
        ),
        example=(
            'Ice-T "Colors": MusicBrainz dates the single "Colors" and the "Colors" '
            "soundtrack both 1988-04-26. With The artist's single the album is the single "
            '"Colors" (1988), album artist Ice-T, waiting for Review (1988 is after 1966); with '
            'The soundtrack it is the "Colors" soundtrack under Various Artists, for Review; '
            "with Both, for Review, the reviewer chooses between them."
        ),
        interactions=(
            "Applies under Lead single before its soundtrack = The artist's single; when that "
            "setting is The soundtrack, a same-day soundtrack takes the song whatever this "
            "setting says. A single titled like one of the act's albums is tagged \"<title> "
            '(single)" (the single-title rule, Single named like an album). B-side before a '
            "soundtrack is not affected. " + _STAMP
        ),
        when_to_change=(
            "Choose The soundtrack to file such songs under the film, or Both, for Review to "
            "decide each pair by hand."
        ),
        safety=_SAFE,
    ),
    "album_choice_single_much_later_album": SettingDetails(
        decides=(
            "An act's album more than Much later album years (5 by default) after the single, as "
            'Bobby Helms\' 1970 "Jingle Bell Rock" after 1957, leaves the song on the single or '
            "takes it for Review. The singles rule (Single later on an album) gives a single the "
            "act's later album; this rule limits it: an album that came that much later keeps the "
            "single as the album. Another recording of the song on an album (an album version, a "
            "re-recording) is judged by the other rules. " + _RESEARCH
        ),
        options=(
            choice(
                "keep_single",
                "Keep the single · Recommended",
                "That album is not the song's album; the single is, with its title, date and "
                "sleeve and the act as album artist, marked single kept: the act's album "
                "carrying the recording came much later. As a single no other album carries "
                "it is written by Full Auto only up to Single-only song, automatic until "
                "(Single-only song, automatic until, 1966). Full Auto also never writes a "
                "much later album that an older saved research run proposed, even with a "
                "catalog's proof of its tracklist.",
            ),
            choice(
                "later_album",
                "The later album, for Review",
                "The later album takes the song, marked single collected on a much later album, "
                "and waits for Review unless a catalog places the song on that album in its "
                "original year.",
            ),
        ),
        default=(
            "Keep the single: it makes the boundary of Much later album the point where a "
            "single stays a single, since an album that much later is seldom the song's "
            "original home."
        ),
        example=(
            'Bobby Helms "Jingle Bell Rock": the 1957 Decca single, and MusicBrainz puts the '
            'same recording on his 1970 album "Jingle Bell Rock", 13 years later. With Keep the '
            'single the album is the single "Jingle Bell Rock / Captain Santa Claus (and His '
            'Reindeer Space Patrol)" (1957), album artist Bobby Helms, written automatically when '
            "its other evidence is strong (1957 is before 1966); with The later album, the 1970 "
            "album, for Review. An album of 1962 (five years after) takes the song either way."
        ),
        interactions=(
            "The boundary is Much later album: more than that many years, so 1963 or later "
            "for a 1957 single at the default 5. Single later on an album = The single when "
            "the album came much later drops every album beyond the boundary whatever this "
            "setting says. An album 8 or more years after the single is also marked "
            "materially later (a fixed guard) and is never written automatically. The Discogs "
            "release proof never lets a Discogs LP outside the boundary replace the single. "
            "Identification (the AcoustID path) still lets any later album take the song. "
            "Full Auto reads this setting when it writes and binds it into the Full Auto "
            "preview when it is not the default. " + _STAMP
        ),
        when_to_change=(
            "Choose The later album to let a much later album take a single's recording, for "
            "Review."
        ),
        safety=_SAFE,
    ),
    "album_choice_band_credit": SettingDetails(
        decides=(
            "What happens when a song's original release is credited to a band while the file "
            "names its singer. Research asks MusicBrainz which bands the file's singer is a member "
            'of (his "member of band" relationships, one cached artist lookup) only when the '
            "recording he is credited with sits on another act's own album or single, or when he "
            "has no release of the song but compilations and live recordings; in that second case "
            "it also searches the band's recording of the song (one search per band, at most two "
            "bands) and opens the one whose length agrees with the file. The band's albums, "
            "singles and EPs then count like the singer's own. " + _RESEARCH
        ),
        options=(
            choice(
                "band",
                "Credit the band, its album · Recommended",
                "A proposal of the band's release takes the band as artist and album artist, "
                "marked released by the singer's band; the band's release is the album. It always "
                "waits for Review: the file's tags and name credit the singer.",
            ),
            choice(
                "singer_name",
                "The singer's name, the band's album",
                "The band's release is the album with the band as album artist, but the artist "
                "stays the singer's as the file names him; marked released by the singer's band, "
                "for Review.",
            ),
            choice(
                "off",
                "The band's releases do not count",
                "No membership lookup and no band search; a release credited to the band is "
                "another act's release, so the singer's song takes a soundtrack, a compilation or "
                "nothing.",
            ),
        ),
        default=(
            "Credit the band, its album: the original release is the band's, so the band is the "
            "act that released the song, whoever the file names."
        ),
        example=(
            'Corey Taylor "Bother" (from the 2002-04-30 Spider-Man soundtrack): MusicBrainz has '
            'the same recording on Stone Sour\'s single and on their album "Stone Sour" '
            "(2002-08-19), and Corey Taylor is a member of Stone Sour. With Credit the band it is "
            'proposed as Stone Sour "Bother" on "Stone Sour" (the act\'s first album after the '
            "soundtrack debut, by the soundtrack-original rule), for Review; with The singer's "
            "name, as Corey Taylor on Stone Sour's album; with The band's releases do not count, "
            "on the Spider-Man soundtrack under Various Artists. Van Morrison \"Baby Please Don't "
            "Go\", in MusicBrainz only on his best-of, is searched as Them's 1964 Decca single."
        ),
        interactions=(
            "During the ranking the band's recording is credited to the singer, so Another "
            "act's recording does not treat it as another act's; Full Auto's Another act or "
            "version and the Review mark keep it for Review either way. The "
            "soundtrack-original rule (Soundtrack or compilation original) and the singles "
            "rule (Single later on an album) then choose among the band's and the singer's "
            "releases as for any act. Only MusicBrainz's membership counts: a singer whose "
            "bands MusicBrainz does not list is not judged. " + _STAMP
        ),
        when_to_change=(
            "Choose The singer's name to keep the file's artist credit while filing the song under "
            "the band's album, or The band's releases do not count to avoid the extra MusicBrainz "
            "lookups."
        ),
        safety=_SAFE,
    ),
    "album_choice_duet_without_primary_album": SettingDetails(
        decides=(
            "Which album a duet gets (a recording MusicBrainz credits to two or more artists) "
            "when its credited primary artist, the first one named, has no album carrying it "
            "while the other singer's album does. The duet rule (Duet) still applies when the "
            "primary artist has such an album: his first album takes the song. " + _RESEARCH
        ),
        options=(
            choice(
                "second_artist_album",
                "The second artist's album · Recommended",
                "The other singer's album is the song's album, with that singer as album artist, "
                "marked the duet's primary artist has no album carrying it; the other singer's "
                "album. Full Auto's usual release proof decides whether it is written "
                "automatically.",
            ),
            choice(
                "duet_single",
                "The duet's single",
                "The duet's own single titled for the song, when MusicBrainz has it on the "
                "recording, is the album instead (the single-only rules apply); without one, the "
                "other singer's album is offered, marked the duet's primary artist has no album "
                "carrying it; Review decides.",
            ),
            choice(
                "review",
                "Keep as is: Review decides",
                "The other singer's album is offered but marked the duet's primary artist has no "
                "album carrying it; Review decides, so nothing is written until a reviewer "
                "approves and the file keeps its tags.",
            ),
        ),
        default=(
            "The second artist's album: the duet stays on an album of one of its credited singers "
            "instead of falling back to a single or waiting for Review."
        ),
        example=(
            'George Michael & Elton John "Don\'t Let the Sun Go Down on Me" (the 1991 live duet): '
            'if MusicBrainz credits George Michael first and only Elton John\'s "Duets" (1993) '
            'carries it, The second artist\'s album gives "Duets" (1993), album artist Elton '
            "John; The duet's single gives the 1991 single \"Don't Let the Sun Go Down on Me\"; "
            "Keep as is leaves the file for Review. (MusicBrainz in fact credits this recording to "
            'Elton John first, so the duet rule gives "Duets" already.)'
        ),
        interactions=(
            "Only under Duet = The credited primary artist's first album; with The earliest "
            "album of either singer every singer's album counts already and this setting is "
            "not read. Featured-artist credit decides how the duet credit is written as the "
            "track artist; the album artist this rule sets is research's and is written as it "
            "stands. A credit MusicBrainz keeps as one name is judged as one act. " + _STAMP
        ),
        when_to_change=(
            "Choose The duet's single to file such duets under their own single, or Keep as is to "
            "decide every one by hand."
        ),
        safety=_SAFE,
    ),
    "album_choice_longer_take": SettingDetails(
        decides=(
            "For a longer or unedited take first issued after the song's album, as the 5:02 \"I "
            'Heard It Through the Grapevine" on 1983\'s "The Big Chill", the proposal takes that '
            "issue or the 1968 album. The file's own take is the recording its fingerprint names "
            "at the file's length (without a fingerprint, the act's recordings of the song at that "
            "length). A catalog album of the song (Apple Music lists each track's length) whose "
            "every listed track of the song is shorter than the file by more than Same performance "
            "within (Same performance within, 12 s) carries another take when the file's own take "
            "first came out more than a year after that album. " + _RESEARCH
        ),
        options=(
            choice(
                "own_first_release",
                "Its own first release · Recommended",
                "That album is not the take's album; the take's own first release is: its earliest "
                "artist album, else its single, else its soundtrack or compilation original (album "
                "artist by the soundtrack rules, for Review), marked a longer take of the song "
                "takes its own first release. Catalog answers of other lengths do not date the "
                "take earlier.",
            ),
            choice(
                "song_album",
                "The song's original album",
                "The catalog album of the song is proposed as if the file were an edit of it "
                "(marked edit not released in the album's era), for Review.",
            ),
        ),
        default=(
            "Its own first release: a longer take is a recording of its own, so its own first "
            "release is its album; this matches Version identity (Version identity set to The "
            "file's own recording)."
        ),
        example=(
            'Marvin Gaye "I Heard It Through the Grapevine" at 5:02: that full take first came '
            'out on "The Big Chill" soundtrack (1983); "In the Groove" (1968) has the 3:16 '
            'album version. With Its own first release the album is "The Big Chill" (1983-09), '
            "album artist Various Artists, for Review; with The song's original album, \"In the "
            'Groove" (1968), for Review.'
        ),
        interactions=(
            "Edit's album decides the opposite case: a shorter radio or single edit still "
            "takes its song's parent album. Version identity and Same performance within "
            "decide which recordings are the file's own take for the accuracy engine; at 12 s "
            "a 5:02 take never merges with a 3:16 one. The soundtrack-original rule "
            "(Soundtrack or compilation original) decides a take whose first release is a "
            "soundtrack or compilation. " + _STAMP
        ),
        when_to_change=(
            "Choose The song's original album to file every take of a song under its original "
            "album, as an edit is."
        ),
        safety=_SAFE,
    ),
    "album_choice_collection_remix": SettingDetails(
        decides=(
            'The 1988 remix of "December, 1963 (Oh, What a Night)" is proposed either on "The 20 '
            "Greatest Hits\", where it first came out, or, like an edit, on the 1975 recording's "
            "album or single. A remix is a recording MusicBrainz or the file's title calls a "
            "remix, a mix or an extended mix, or one MusicBrainz releases only on remix or DJ-mix "
            "albums. The new-recording rule (New recording on a collection) takes the collection "
            "for a new recording first released on it; this rule treats a remix as such a new "
            'recording. A remix is never a "brand-new song" of a hits collection (New song on a '
            "hits collection). " + _RESEARCH
        ),
        options=(
            choice(
                "collection",
                "That collection · Recommended",
                "As for a new recording, the collection the recording the fingerprint names was "
                "first released on is proposed, marked new recording first released on the act's "
                "collection and remix first released on the act's collection; Review confirms the "
                "recording.",
            ),
            choice(
                "original_album",
                "The original song's album",
                "The remix's collection is not proposed; the original song's album (or what "
                "research ranks next) is, as for an edit.",
            ),
        ),
        default=(
            "That collection: a remix is a new recording, and the collection is where it first "
            "came out, as the new-recording rule says for any new recording."
        ),
        example=(
            'Frankie Valli & The Four Seasons "December, 1963 (Oh, What a Night)": the 1988 '
            'remix first came out on the hits collection "The 20 Greatest Hits" (1988). With '
            'That collection it is proposed as "The 20 Greatest Hits" (1988), for Review; with '
            "The original song's album, as the 1975 recording's album \"Who Loves You\" or its "
            "single, as research finds them."
        ),
        interactions=(
            "New recording on a collection must be That collection or Both, for Review for "
            "the collection to be proposed at all; New song on a hits collection never takes "
            "a remix. Album that collects hits still keeps the collection from counting as "
            "the album of the songs it only collects. " + _STAMP
        ),
        when_to_change=(
            "Choose The original song's album to file remixes with the song's original album."
        ),
        safety=_SAFE,
    ),
    "album_choice_promo_release": SettingDetails(
        decides=(
            "Whether a promotional release counts as a song's first release. MusicBrainz releases "
            "with status Promotion never count, whichever choice (research reads only official "
            "releases, and dates an album by its earliest official one); this setting decides the "
            'Discogs release proof, where a release whose formats list "Promo" is a promotional '
            "pressing. " + _RESEARCH
        ),
        options=(
            choice(
                "commercial_only",
                "Never the first release · Recommended",
                "A Discogs promotional pressing is no proof of the original release and does not "
                "date the song earlier; the first commercial release is the proof, marked a "
                "promotional release does not count as the first release when a promotional "
                "pressing came first.",
            ),
            choice(
                "any_official",
                "Count like any release",
                "A Discogs promotional pressing counts like any release, as proof or as an earlier "
                "release of the song.",
            ),
        ),
        default=(
            "Never the first release: a promotional pressing was not sold to the public, so the "
            "first commercial release is the song's original release."
        ),
        example=(
            'Bruce Springsteen "Santa Claus Is Comin\' to Town" (recorded live in 1975): first '
            'pressed on a 1980 promotional single, then released on "In Harmony 2" (1981). With '
            "Never the first release the promotional single proves nothing and the first "
            "commercial release decides; with Count like any release a Discogs proof may propose "
            "the 1980 promotional single."
        ),
        interactions=(
            "Read by the Discogs release proof (Discogs release proof, Discogs proof until) "
            "and the earliest-release search of the accuracy engine (Earliest qualifying "
            "release) through the releases it may count. A MusicBrainz release marked "
            "Promotion never counts either way. " + _STAMP
        ),
        when_to_change=(
            "Choose Count like any release only for a collection of promotional pressings filed as "
            "such."
        ),
        safety=_SAFE,
    ),
    "album_choice_split_soundtrack": SettingDetails(
        decides=(
            "The album artist of a soundtrack MusicBrainz credits to exactly two names, the "
            "song's own act one of them: a singer's songs and a composer's score on one "
            "album. The several-name soundtrack rule (Soundtrack credited to several names) "
            "gives a soundtrack credited to several names Various Artists; this rule answers "
            "the two-name split first. MusicBrainz's credit names are needed (an older cache "
            "may lack them); a credit whose names are unknown stays with the several-name "
            "soundtrack rule. " + _RESEARCH
        ),
        options=(
            choice(
                "singer_and_composer",
                "Each track's own act · Recommended",
                "Each track's own act is its album artist, the singer for his songs and the "
                "composer for the score tracks, marked soundtrack split between a singer's songs "
                "and a composer's score. Plex then shows the album under both names. As a "
                "soundtrack original the proposal waits for Review.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "The soundtrack is credited to several names, so its album artist is Various "
                "Artists (the several-name soundtrack rule), for Review.",
            ),
        ),
        default=(
            "Each track's own act: it treats the singer's songs as the mixed-credit "
            "soundtrack rule (Soundtrack credited to an artist and Various Artists) does and "
            "the score as the film-composer rule (Film soundtrack by one composer) does."
        ),
        example=(
            'The Electric Horseman (1979), credited to Willie Nelson and Dave Grusin: "Mammas '
            "Don't Let Your Babies Grow Up to Be Cowboys\" takes album artist Willie Nelson and a "
            "score track takes Dave Grusin; with Various Artists both are Various Artists."
        ),
        interactions=(
            "Soundtrack credited to several names still decides three names or more (The Last "
            "Emperor). A soundtrack credited to the artist and to Various Artists follows "
            "Soundtrack credited to an artist and Various Artists, one composer's follows "
            "Film soundtrack by one composer. A two-composer score whose tracks credit each "
            "composer alone is split the same way; choose Various Artists for such a library. "
            + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists to keep every two-name soundtrack under one album artist."
        ),
        safety=_SAFE,
    ),
    "album_choice_repackage_release": SettingDetails(
        decides=(
            "Whether an EP or an LP that only repackages recordings the act released before "
            "counts as a song's album. Research judges the act's EP that would be a single's "
            "later album (the EP rule, EP after a single) by MusicBrainz's first-release "
            "dates of its tracks: when every track of its earliest edition (two or more) came "
            "out before the EP, it repackages them. The Discogs release proof judges an LP by "
            "Discogs: it repackages when Discogs describes it as a compilation or it came out "
            "on a budget reissue label of the LP era (Mercury's Wing, RCA Camden, Columbia's "
            "Harmony, Pickwick, Crown, Design, Somerset, Tops, Hilltop and others). " + _RESEARCH
        ),
        options=(
            choice(
                "compilation",
                "A compilation, not the album · Recommended",
                "Such an EP or LP is a compilation, never the song's album, so the single stays "
                "the album, marked EP or budget LP that repackages earlier releases counts as a "
                "compilation. An EP with new recordings still counts as the single's later album "
                "(the EP rule).",
            ),
            choice(
                "album",
                "Counts as an album",
                "The EP or LP counts as the song's album like any other (the EP rule for an EP, "
                "the singles rule and the Discogs proof's LP rule for an LP).",
            ),
        ),
        default=(
            "A compilation, not the album: an EP or budget LP of recordings released before adds "
            "no new recording, so the single stays the song's original release."
        ),
        example=(
            'The Diamonds "The Stroll": the Discogs proof found the 1958 single "The Stroll / '
            'You Baby You" and the 1959 Wing LP "America\'s Famous Song Stylists", a budget LP '
            "of their singles. With A compilation, not the album the single (1958) stays the "
            "album; with Counts as an album the Wing LP (1959) takes it. Matt Monro's 1963 EP "
            '"From Russia with Love" repackaged his single of the same year and is no album of '
            "the song."
        ),
        interactions=(
            "EP after a single decides whether an EP with new recordings counts. The singles "
            "rule (Single later on an album) and the Discogs proof's LP rule (Discogs LPs) "
            "decide the rest. A longer LP of older recordings is caught by Album that "
            "collects hits whatever this setting says. " + _STAMP
        ),
        when_to_change=(
            "Choose Counts as an album only for a library that files songs under such budget "
            "reissues or repackaging EPs."
        ),
        safety=_SAFE,
    ),
}

__all__ = ["DETAILS"]
