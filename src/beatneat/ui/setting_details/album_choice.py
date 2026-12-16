"""Explanations of Settings > Naming: the album-choice rules.

The library-curation rules that choose a track's album, each a setting
(``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md). Each explanation
says how its rule works, what every choice does to a track's album, album artist and date and
whether Full Auto may write it, with one real example and the neighbouring rules.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

# Shared sentences.
_RESEARCH = (
    "Deep Research reads it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches every "
    "track whose research is not settled under the new value; at the default the stamp carries "
    "no album-choice segment. Not bound into the Full Auto preview."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_single_later_album": SettingDetails(
        decides=(
            "Which album a song gets when the act first released it on its own single (the single "
            "titled for the song) and an album of the act later carried the same recording. By "
            "default a song a single introduced belongs to the album that collected it, with that "
            "album's title, original date and the act as album artist; a song no album ever "
            "carried keeps its single as the album, with the single's date. An album here is the "
            "act's own official MusicBrainz Album without a compilation, soundtrack, live or remix "
            "type. " + _RESEARCH
        ),
        options=(
            choice(
                "later_album",
                "The artist's later album · Recommended",
                "An album up to Much later album (Much later album, 5) years after the single "
                "takes the song and Full Auto may write it with its usual proof (one two or "
                "more years later is marked single later collected on its original album, for "
                "information only). An album beyond that boundary is decided by the "
                "much-later-album rule (Album years after the single): at its default, "
                "`keep_single`, the single stays the album, marked single kept: the act's "
                "album carrying the recording came much later; at `later_album` the album "
                "takes the song, marked single collected on a much later album, and waits for "
                "Review unless a catalog places the song on the album's original tracklist.",
            ),
            choice(
                "original_single",
                "The single when the album came much later",
                "A fixed cap: an album more than Much later album years after the single is never "
                "the song's album, whatever the much-later-album rule says, so the single stays "
                "the album (or an earlier album that carries the song is proposed); an album "
                "within the boundary still takes the song. Discogs release proof follows it too: "
                "under this choice an LP Discogs lists within the boundary does not replace the "
                "Discogs single.",
            ),
        ),
        default=(
            "The artist's later album: radio and single edits take their song's album, and a "
            "song a single introduced belongs to the album that collected it. With the "
            "much-later-album rule (Album years after the single) at its default, an album "
            "beyond Much later album does not take the song: the single stays."
        ),
        example=(
            'Bobby Helms "Jingle Bell Rock": the Decca single came out in 1957, and MusicBrainz '
            'also lists the same recording on his album "Jingle Bell Rock" of 1970, 13 years '
            'later. With "The artist\'s later album" and the much-later-album rule at its default '
            'the album is the single "Jingle Bell Rock" (1957), album artist Bobby Helms; with '
            "that rule at `later_album` the 1970 album is proposed and waits for Review; with "
            '"The single when the album came much later" the 1957 single stays whatever that '
            "rule says. An album within five years of its single (a 1961 single on the act's 1962 "
            "album) takes the song under either choice."
        ),
        interactions=(
            "Much later album is the boundary of this rule and of the much-later-album rule "
            "(Album years after the single), which decides an album beyond the boundary only "
            "while this setting is The artist's later album; The single when the album came "
            "much later drops every such album whatever that rule says. With the "
            "much-later-album rule at its default both choices give a song the same album. An "
            "album eight or more years after the single is also marked materially later by a "
            "fixed guard (not a setting), which keeps it from Full Auto. The act's EP counts "
            "as a later album (the EP rule, EP after a single); an EP or budget LP that only "
            "repackages earlier releases does not (the repackage rule, EP or budget LP of "
            "earlier releases), nor does an album that collects the act's hits (Album that "
            "collects hits). A single kept as the album is written by Full Auto only up to "
            "Single-only song, automatic until. Identification's quick AcoustID proposals "
            "take any later album; Deep Research's follow these settings. " + _STAMP
        ),
        when_to_change=(
            "Keep the default. Choose The single when the album came much later only to keep a "
            "fixed cap while the much-later-album rule is set to the later album, or to keep a "
            "Discogs-proven single over an LP of the following years."
        ),
        safety=_SAFE,
    ),
    "album_choice_much_later_album_years": SettingDetails(
        decides=(
            "How many years after a song's single, or its soundtrack debut, a later album of "
            "the act still counts as the song's ordinary album. An album more than this many "
            "years later is a much later album: under the singles rule (Single later on an "
            "album) and the much-later-album rule (Album years after the single) the single "
            "then stays the album. Research also reads it in four other places: an official "
            "soundtrack counts as the song's album of its era (and is ordered against the "
            "act's single by the lead-single rule, Lead single before its soundtrack) only "
            "within this many years after the single; a catalog-only album later than that "
            "counts only with a structured studio-album statement; an artist album more than "
            "this many years after a soundtrack debut is marked single collected on a much "
            "later album; and a Discogs LP replaces the Discogs single only within this "
            "window. " + _RESEARCH
        ),
        options=(
            level(
                "1-4",
                "Fewer later albums count: at 1 an album two years after its single is already "
                "much later, so more singles stay the album (the much-later-album rule) and more "
                "album proposals wait for Review.",
            ),
            level(
                "5",
                "The default boundary: an album up to five years after the single takes the song; "
                "one six or more years later is much later.",
            ),
            level(
                "6-30",
                "Albums up to that many years after the single take the song as ordinary later "
                "albums, and the much-later-album rule keeps fewer singles.",
            ),
        ),
        default=(
            "5 years: an album more than five years after its single is often a mislabeled "
            "collection rather than the song's album."
        ),
        example=(
            'Bobby Helms "Jingle Bell Rock": the Decca single of 1957 and his album "Jingle '
            'Bell Rock" of 1970, 13 years later. At any value from 1 to 12 the 1970 album is much '
            "later: with the much-later-album rule at its default the single (1957) stays the "
            "song's album, and with that rule at `later_album` the album is proposed and waits for "
            "Review unless a catalog proves it. At 13 or more this setting no longer stops the "
            "album, but the fixed eight-year guard still marks it materially later, so it waits "
            "for Review."
        ),
        interactions=(
            "It is the boundary of Single later on an album and of the much-later-album rule "
            "(Album years after the single): The single when the album came much later drops "
            "every album beyond it, and The artist's later album reaches an album beyond it "
            "only while the much-later-album rule is set to `later_album`. Lead single before "
            "its soundtrack compares the single only with soundtracks inside it. Values above "
            "7 matter less than they seem: an album eight or more years after the single is "
            "marked materially later by a fixed guard (not a setting) and Full Auto never "
            "writes it on its own. " + _STAMP
        ),
        when_to_change=(
            "Lower it to keep more singles and review more late albums by hand; raise it (up to 7) "
            "for an act whose singles routinely reached its albums a few years later."
        ),
        safety=_SAFE,
    ),
    "album_choice_va_original_later_album": SettingDetails(
        decides=(
            "Which album a song gets when its first release was a soundtrack or a multi-artist "
            "compilation and an album of the performing act carried it later. By default such a "
            "song takes the first artist album that carried it; only a song no artist album ever "
            "carried keeps the soundtrack or compilation as its album, with album artist Various "
            "Artists (or the credit the soundtrack rules give), its own date and cover. An artist "
            "album is an official MusicBrainz release group of type Album with no compilation or "
            "soundtrack type; the act's own greatest-hits collection is not one. " + _RESEARCH
        ),
        options=(
            choice(
                "first_artist_album",
                "The first artist album that carried it · Recommended",
                "The first artist album that carried the song after the soundtrack or compilation "
                "is proposed, with its title, original date and the act as album artist, marked "
                "song debuted on a soundtrack before this artist album; that marker always holds "
                "it for Review, so Full Auto never writes it on its own. Without a later artist "
                "album the soundtrack or compilation is the album, marked original release is a "
                "soundtrack or compilation, also for Review.",
            ),
            choice(
                "keep_va_original",
                "Keep the original soundtrack or compilation",
                "When every artist album that carries the song came after the soundtrack or "
                "compilation, that original ranks first with its own album artist, date and cover, "
                "marked original soundtrack or compilation kept over a later artist album; the "
                "artist album is still offered below it. Review confirms it, as every soundtrack "
                "or compilation original.",
            ),
        ),
        default=(
            "The first artist album: the song belongs to its act's album, and only a song no "
            "artist album carries stays under Various Artists."
        ),
        example=(
            'Berlin "Take My Breath Away": first released on the "Top Gun" soundtrack (May '
            '1986, Various Artists), then on Berlin\'s album "Count Three & Pray" later in 1986. '
            'With "The first artist album that carried it" the album is "Count Three & Pray" '
            '(1986), album artist Berlin; with "Keep the original soundtrack or compilation" it '
            'is the "Top Gun" soundtrack (1986), album artist Various Artists. Both wait for '
            "Review."
        ),
        interactions=(
            "The soundtrack credit rules decide first whether a soundtrack is itself the "
            "act's album: one credited to the act alone (the artist-soundtrack rule, "
            "Soundtrack credited to the artist) or to the act and Various Artists (the "
            "mixed-credit soundtrack rule, Soundtrack credited to an artist and Various "
            "Artists), and a label compilation credited to the act for his own songs (the "
            "artist-credited compilation rule, Compilation credited to an artist). An artist "
            "album that carries the song only as a bonus track (the bonus-track rule, "
            "Bonus-track album) or only on much later editions (Later edition) does not "
            "count, so the original stays. A duet takes its primary artist's album (the duet "
            "rule, Duet). When the act's own single came before the soundtrack, the single "
            "rules decide (Lead single before its soundtrack, B-side before a soundtrack). "
            "The album artist of a kept soundtrack follows Soundtrack credited to composers, "
            "Film soundtrack by one composer and Soundtrack credited to several names. " + _STAMP
        ),
        when_to_change=(
            "Choose Keep the original only for a library organised by the film or compilation a "
            "song came from rather than by the acts' albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_bonus_track_album": SettingDetails(
        decides=(
            "An act's album whose standard edition lacks a song that only some first-year "
            "editions add either loses 0.35 confidence and gives way to another proposal, or "
            "stays first and is held for Review. By default such an album is not the song's "
            "album. " + _RESEARCH
        ),
        options=(
            choice(
                "not_counted",
                "Does not count · Recommended",
                "When the bonus-track album would lead, another proposal of the same song "
                "that is no bonus track (an album or the act's single) moves above it; "
                "without one, the soundtrack or compilation the song first came out on does, "
                "with album artist Various Artists (or its credit under the soundtrack "
                "rules), marked the act's album carries the song only as a bonus track, for "
                "Review. The album loses 0.35 confidence and ranks just below. When nothing "
                "else ever released the song, the edition-only rule (Song only on an edition) "
                "decides: by default the edition that added it is the album, with that "
                "edition's own title and date. For a single, an album that carries another "
                "recording of the song only on editions more than Later edition years after "
                "its first release, or only as a live, demo or remix version, does not count "
                "as an album of the song either.",
            ),
            choice(
                "review",
                "Stays first and is held for Review",
                "The bonus-track album stays the leading proposal, with the album's title and "
                "date, and its marker holds it for Review; the edition-only rule does not "
                "apply. The flagged-release order (Flagged releases) can still rank a cleaner "
                "release of the same act above it.",
            ),
        ),
        default=(
            "Does not count: a bonus track on a regional or deluxe edition is not the song's album."
        ),
        example=(
            'Aaliyah "Try Again": first released on the "Romeo Must Die" soundtrack (2000); '
            'her album "Aaliyah" (2001) carries it only as a bonus track of some editions. With '
            '"Does not count" the album is "Romeo Must Die: The Album" (2000), album artist '
            'Various Artists, for Review; with "Stays first and is held for Review" the proposal '
            'is "Aaliyah" (2001), album artist Aaliyah, held for Review.'
        ),
        interactions=(
            "Later edition handles albums whose every edition with the song came later; "
            "together the two settings make up the bonus-track rule. The edition-only rule "
            "(Song only on an edition) answers when a bonus or deluxe edition is the song's "
            'only original release (The Lion King "The Morning Report", first on the 2003 '
            "Special Edition); it applies only under Does not count. The original soundtrack "
            "or compilation is offered only when the song debuted on one (Soundtrack or "
            "compilation original). Release positions read one cached browse per proposal, "
            "for the three leading ones. " + _STAMP
        ),
        when_to_change=(
            "Choose Stays first only to see the bonus-track album as the first proposal in Review."
        ),
        safety=_SAFE,
    ),
    "album_choice_late_edition_years": SettingDetails(
        decides=(
            "How many years after an album's first release an edition of it may still be the one "
            "that carries the song. When every edition of the album's release group that carries "
            "the recording came more than this many years after the group's first release (a later "
            "deluxe, anniversary, reissue or regional edition added the song), the album is not "
            "the song's album, unless a catalog proves the song on its original tracklist. This is "
            "the bonus-track rule applied to later and regional editions: an edition that added "
            "the song counts like a bonus track. " + _RESEARCH
        ),
        options=(
            level("0", "Only editions of the album's first year count."),
            level(
                "1",
                "Editions of the album's first year and of the next year count as the album "
                "itself; later ones do not.",
            ),
            level("2-10", "Editions up to that many years after the first release count too."),
        ),
        default=(
            "1 year: regional editions of the first year and the year after are the same album, "
            "later ones are not."
        ),
        example=(
            'Pink Floyd "Arnold Layne": the single of March 1967; "The Piper at the Gates of '
            'Dawn" (August 1967) carries the song only on its 40th-anniversary edition of 2007. '
            "That edition came 40 years after the album, so at any value Piper is not the song's "
            'album and the 1967 single "Arnold Layne" is (held for Review, being after 1966). An '
            "edition of the album's first year (0) or of the year after (1) would carry the song "
            "as the album."
        ),
        interactions=(
            "Works with Bonus-track album for first-year editions that only some regions "
            "carry, and under its default also for singles: an album that carries another "
            "recording of the song only on such late editions is no album of the song. When a "
            "late edition is the song's only release (no single, no other album), the "
            "edition-only rule (Song only on an edition) takes that edition by default, with "
            "its own title and date. Under Edit's album The song's original album, a "
            "catalog's proof that the song was on the album's original tracklist lifts this "
            "rule. " + _STAMP
        ),
        when_to_change=(
            "Lower it to 0 for a strict first-year rule; raise it when an album's first editions "
            "are poorly catalogued and later reissues are the ones MusicBrainz links."
        ),
        safety=_SAFE,
    ),
    "album_choice_duet_album": SettingDetails(
        decides=(
            'When each singer has an album with the song, "A Whole New World" is proposed on '
            'Peabo Bryson\'s "Through the Fire" (1994) with "Passion" below it, or on Regina '
            'Belle\'s earlier "Passion" (1993). A duet is a recording MusicBrainz credits to two '
            "or more artists by name; its first credited artist is the primary artist. By default "
            "the duet belongs to the credited primary artist's first album with the song. "
            + _RESEARCH
        ),
        options=(
            choice(
                "primary_artist",
                "The credited primary artist's first album · Recommended",
                "The primary artist's first album with the song leads, with that album's title and "
                "original date. An album credited only to the other singer is marked album of the "
                "duet's other singer, not the credited primary artist, ranks just below with 0.35 "
                "less confidence and waits for Review, and it no longer counts as an earlier album "
                "of the song (which would hold the primary artist's album). An album credited to "
                "the duet itself counts as the primary artist's.",
            ),
            choice(
                "earliest_album",
                "The earliest album of either singer",
                "Both singers' albums count alike and the earliest leads; the primary artist's "
                "later album is then marked as having an earlier album of the song and waits for "
                "Review.",
            ),
        ),
        default=(
            "The credited primary artist's first album: MusicBrainz's credit order names the "
            "duet's primary artist, and the duet is filed with that artist's albums."
        ),
        example=(
            'Peabo Bryson & Regina Belle "A Whole New World": first on the "Aladdin" '
            "soundtrack (1992), then on Regina Belle's \"Passion\" (1993) and Peabo Bryson's "
            '"Through the Fire" (1994). MusicBrainz credits Peabo Bryson first, so with "The '
            'credited primary artist\'s first album" the album is "Through the Fire" (1994), '
            'with "Passion" offered below it; with "The earliest album of either singer" it is '
            '"Passion" (1993). Either waits for Review, because the song debuted on a soundtrack.'
        ),
        interactions=(
            "Only recordings whose MusicBrainz credit names its artists separately are "
            "judged; a duet credited as one name (an old cache) is one act. When the primary "
            "artist has no album carrying the song this rule has nothing to decide: the "
            "duet-without-primary-album rule (Duet without the primary artist's album) does, "
            "by default the second artist's album with that artist as album artist (George "
            'Michael & Elton John "Don\'t Let the Sun Go Down on Me" on Elton John\'s "Duets", '
            "1993). A duet that debuted on a soundtrack follows Soundtrack or compilation "
            "original first. Featured-artist credit decides the written artist; a duet's "
            "joint credit is no featured credit and is kept whole. " + _STAMP
        ),
        when_to_change=(
            "Choose the earliest album only if duets should follow whichever singer released the "
            "song on an album first."
        ),
        safety=_SAFE,
    ),
    "album_choice_hits_collection_debut": SettingDetails(
        decides=(
            "Which album a brand-new song gets when it was first released on the act's own hits "
            "collection (an official MusicBrainz Album of type Compilation credited to the act) "
            "and no artist album, soundtrack or multi-artist compilation carries it. Brand new "
            "means nothing released the song before the collection but the act's own single or EP "
            "at most one year earlier. By default the collection is the song's album. " + _RESEARCH
        ),
        options=(
            choice(
                "hits_collection",
                "The hits collection · Recommended",
                "The collection is proposed above the lead single, with its title and date and the "
                "act as album artist, marked brand-new song first released on the act's own hits "
                "collection. That marker always holds it for Review, and Full Auto's compilation "
                "holds keep collection titles away too.",
            ),
            choice(
                "single",
                "Its lead single",
                "The song's single is its album, as for any song no album carries; Full Auto "
                "writes it only up to Single-only song, automatic until.",
            ),
        ),
        default=(
            "The hits collection: the collection is where the new song was first released on an "
            "album."
        ),
        example=(
            'Ronnie Milsap "Smoky Mountain Rain", a new song on his "Greatest Hits" of 1980: '
            'with "The hits collection" the album is "Greatest Hits" (1980), album artist '
            'Ronnie Milsap, for Review; with "Its lead single" it is the 1980 single "Smoky '
            'Mountain Rain". Paul Simon\'s "Slip Slidin\' Away", whose single (September 1977) '
            'provably came before "Greatest Hits, Etc." (November 1977), keeps the single '
            "under the single-before-hits-collection rule (Single before a hits collection)."
        ),
        interactions=(
            "The single-before-hits-collection rule (Single before a hits collection) answers "
            "first: when the act's single titled for the song came out provably before the "
            "collection, at most a year earlier, the single is the album by default and the "
            "collection is not proposed. The new-recording rule (New recording on a "
            "collection) covers a new recording of an older song first released on the act's "
            "collection, and the collection-remix rule (Remix on a hits collection) a remix "
            "first released there. A song released earlier than its lead single is not brand "
            "new. Hold compilation albums keeps Full Auto off the collection too. " + _STAMP
        ),
        when_to_change=(
            "Choose the lead single to keep such songs on their singles, as other songs no album "
            "carries are."
        ),
        safety=_SAFE,
    ),
    "album_choice_hits_collection_album": SettingDetails(
        decides=(
            "A plain Album, not typed Compilation, that really gathers the act's older tracks "
            "either ranks below each song's single or earlier album, never written by Full Auto, "
            "or is proposed like a studio album. Research reads the album's standard tracklist "
            "and its tracks' first releases: with six or more tracks, when most were first "
            "released two or more years earlier, or a third or more were, from three or more "
            "different years, the album is marked album collects the act's earlier recordings. An "
            "act's greatest-hits album is not an artist album, and this setting applies that to "
            "such albums. " + _RESEARCH
        ),
        options=(
            choice(
                "not_artist_album",
                "Not the song's album · Recommended",
                "The marked album ranks below an earlier release of the song (an earlier "
                "album or the song's single), and no Full Auto route writes it: the identity "
                "route keeps the file's album. A collection chosen by the hits-collection "
                "debut rule (New song on a hits collection) or the new-recording rule (New "
                "recording on a collection) is exempt.",
            ),
            choice(
                "artist_album",
                "The song's album",
                "Such albums are not marked: a hits collection MusicBrainz types as a plain Album "
                "can be proposed and written like a studio album, with its title and date.",
            ),
        ),
        default=(
            "Not the song's album: only a release group of type Album that is not a collection is "
            "an artist album."
        ),
        example=(
            'Fats Domino "Fats Domino Swings" (1959): MusicBrainz types it a plain Album, but '
            "ten of its twelve tracks are his singles of 1950 to 1957. With \"Not the song's "
            'album" each of those songs keeps its original single or earlier album, and the 1959 '
            'LP ranks below it; with "The song\'s album" the LP is not marked and can be proposed '
            "and written as the songs' 1959 album."
        ),
        interactions=(
            "New song on a hits collection decides the one exception, a brand-new song first "
            "released on the collection. An EP or budget LP that only repackages earlier "
            "releases is a compilation under the repackage rule (EP or budget LP of earlier "
            "releases). Flagged releases ranks a marked album below a cleaner release of the "
            "song. The detection's thresholds (two years, six tracks, three distinct years) "
            "are fixed: they were calibrated on real library data. " + _STAMP
        ),
        when_to_change=(
            "Keep the default. Choose The song's album only to compare with research that does not "
            "mark such collections."
        ),
        safety=_SAFE,
    ),
    "album_choice_b_side_before_soundtrack": SettingDetails(
        decides=(
            "A song the act first issued on a single or EP titled for another song, then only on "
            "a soundtrack or multi-artist compilation, goes to Review with that single or that "
            "soundtrack. By default the act's single is the song's album. This applies only when "
            "every release before the soundtrack is the act's own single or EP. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_single",
                "The artist's single · Recommended",
                "The earliest such single is the album, with its title, date and sleeve and the "
                "act as album artist, marked song is another side of the act's single, released "
                "before the soundtrack. That marker always holds it for Review: Full Auto never "
                "writes a B-side single on its own.",
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The later soundtrack or compilation is the album, with its own album artist "
                "(Various Artists, or the credit the soundtrack rules give), date and cover, for "
                "Review.",
            ),
        ),
        default=(
            "The artist's single: the act released the song first, on its own single, so the song "
            "stays with the act rather than a later soundtrack (as with the Weezer, Soundgarden "
            "and The Cranberries B-sides on 1990s soundtracks)."
        ),
        example=(
            'Weezer "Susanne": the B-side of the "Buddy Holly" single (1994), then on the '
            '"Mallrats" soundtrack (1995), never on a Weezer studio album. With "The artist\'s '
            'single" the album is "Buddy Holly" (1994), album artist Weezer; with "The '
            'soundtrack" it is "Mallrats" (1995), album artist Various Artists. Both wait for '
            "Review."
        ),
        interactions=(
            "A single titled for the song is Lead single before its soundtrack. Dates compare "
            "by year and month: a single of the soundtrack's own month does not come first. A "
            'single titled like one of the act\'s albums is written "<title> (single)" (the '
            "single-title rule, Single named like an album). " + _STAMP
        ),
        when_to_change=(
            "Choose the soundtrack to file such songs under the film or compilation instead of a "
            "single named after another song."
        ),
        safety=_SAFE,
    ),
    "album_choice_lead_single_before_soundtrack": SettingDetails(
        decides=(
            "Which album a song gets when the act's single titled for the song came out before the "
            "soundtrack it promotes, even by days, and no artist album ever carried it. By default "
            "the single is the album. Dates are MusicBrainz's own, compared at the precision both "
            "share, the day included; only official soundtracks up to Much later album years after "
            "the single are compared. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_single",
                "The artist's single · Recommended",
                "The single is the album, with its title, date and sleeve and the act as "
                "album artist, marked the act's single came out before the soundtrack, and "
                "the soundtrack is not proposed. As a single-only original it is written by "
                "Full Auto only up to Single-only song, automatic until (Single-only song, "
                "automatic until, 1966); later singles wait for Review. A soundtrack provably "
                "first takes the song (for Review). Dates equal only at a coarser precision "
                "(the same month, one date lacking its day) cannot be ordered: both are "
                "offered and held.",
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "A soundtrack of the single's year or the next ranks above the single as the "
                "song's album, with its own album artist (Various Artists, or the credit the "
                "soundtrack rules give), date and cover, for Review; a soundtrack of the same "
                "day takes the song too, whatever the same-day rule (Single and soundtrack "
                "the same day) says.",
            ),
        ),
        default=(
            "The artist's single, even when the single came only days before the soundtrack: the "
            "act released the song first, on its own single."
        ),
        example=(
            'Taylor Swift "Crazier": the single came out 2009-03-17, the "Hannah Montana: The '
            'Movie" soundtrack 2009-03-24. With "The artist\'s single" the album is the single '
            '"Crazier" (2009), album artist Taylor Swift, waiting for Review (2009 is after '
            '1966); with "The soundtrack" it is "Hannah Montana: The Movie" (2009) under '
            "Various Artists, for Review."
        ),
        interactions=(
            "The same-day rule (Single and soundtrack the same day) extends this rule to a "
            "single and a soundtrack of the same day (two full dates): by default the single "
            'counts first (Ice-T "Colors", both 1988-04-26); with this setting at The '
            "soundtrack a same-day soundtrack takes the song too. B-side before a soundtrack "
            "answers for a single titled for another song. A soundtrack credited to the act "
            "itself is the act's album (Soundtrack credited to the artist, Soundtrack "
            "credited to an artist and Various Artists), not a soundtrack after the single. A "
            'single titled like one of the act\'s albums is "<title> (single)" (the '
            "single-title rule, Single named like an album). " + _STAMP
        ),
        when_to_change=(
            "Choose the soundtrack to file lead singles under the soundtrack they promote."
        ),
        safety=_SAFE,
    ),
    "album_choice_artist_soundtrack": SettingDetails(
        decides=(
            "A soundtrack MusicBrainz credits to the one act singing the song can rank as that "
            'act\'s album, so a later studio album does not take the song, as "Magnolia" keeps '
            'Aimee Mann\'s "Save Me". Every official release of the MusicBrainz release group '
            "must credit that act alone (or the act's own name variant). By default it does, like "
            "a studio album. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_album",
                "The artist's album · Recommended",
                "The soundtrack ranks as the act's album, with its soundtrack title and date "
                "and the act as album artist, marked soundtrack credited to the artist counts "
                "as the artist's album; a later studio album does not take the song from it. "
                "Full Auto may write it like any proven album, but a title that names a "
                'soundtrack ("Music from the Motion Picture") is still held for Review by the '
                "compilation-title check. A stage cast album credited like the recording (Les "
                "Misérables, to its composer) is not a performer's album (Soundtrack credited "
                "to composers, Film soundtrack by one composer).",
            ),
            choice(
                "soundtrack",
                "A soundtrack like any other",
                "The soundtrack is a soundtrack original. A later studio album of the act takes "
                "the song (held for Review as a soundtrack debut); without one the soundtrack is "
                "proposed for Review with the act as album artist (its own credit).",
            ),
        ),
        default=(
            "The artist's album: a soundtrack credited to the act alone is the act's own record, "
            "like a studio album."
        ),
        example=(
            'Aimee Mann "Save Me": first released on the "Magnolia" soundtrack (1999), which '
            'MusicBrainz credits to Aimee Mann, then on her album "Bachelor No. 2" (2000). With '
            '"The artist\'s album" the album is "Magnolia" (1999), album artist Aimee Mann; '
            'with "A soundtrack like any other" it is "Bachelor No. 2" (2000), for Review.'
        ),
        interactions=(
            "Archival score album excludes a score album of the act issued Archival score "
            "after years or more after another soundtrack of the song. A soundtrack credited "
            "to the act on some releases and to Various Artists on others follows Soundtrack "
            "credited to an artist and Various Artists; one credited to several names, the "
            "act among them, follows Soundtrack credited to several names and Soundtrack of a "
            "singer and a composer. A recording MusicBrainz credits to several artists is "
            "never one performer's soundtrack. " + _STAMP
        ),
        when_to_change=(
            "Choose A soundtrack like any other to keep artist soundtracks below the artist's "
            "studio albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_composer_soundtrack_artist": SettingDetails(
        decides=(
            "When a song first came out on a soundtrack or cast album MusicBrainz credits to "
            'others than its act, as "Mary Poppins" to the Sherman Brothers, its album artist is '
            "either Various Artists or that credit. That credit is typically the composers, as "
            'Rodgers & Hammerstein for "South Pacific". By default the album artist is Various '
            "Artists. A film soundtrack credited to one composer takes that composer under the "
            "film-composer rule (Film soundtrack by one composer), so under the default this "
            "setting decides the stage cast albums and the credits of several names. " + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists · Recommended",
                "Album artist Various Artists for a stage show's cast album (its title says "
                "Broadway, Original Cast, the Musical ...) and for a soundtrack credited to "
                "several other names; a film soundtrack credited to one composer or one "
                "music-director act takes that name under the film-composer rule. The album, date "
                "and cover stay the soundtrack's, for Review like every soundtrack original.",
            ),
            choice(
                "release_credit",
                "Its own credit (the composers)",
                "The release's own credit is the album artist, whatever kind of soundtrack it is: "
                "a cast album takes its composers, a film soundtrack its composer or composers, "
                "and the film-composer rule no longer matters. The tool reads release credits, not "
                "composer relationships, so any soundtrack credited to someone other than the "
                "song's act takes that credit.",
            ),
        ),
        default=("Various Artists: the songs are the cast's, the credit is the writers'."),
        example=(
            'Julie Andrews "A Spoonful of Sugar": first released on the "Mary Poppins" '
            "soundtrack (1964), which MusicBrainz credits to the songwriters Richard M. Sherman "
            'and Robert B. Sherman. With "Various Artists" the album is "Mary Poppins" (1964), '
            'album artist Various Artists; with "Its own credit (the composers)" the album '
            "artist is the Shermans' credit as MusicBrainz writes it."
        ),
        interactions=(
            "The film-composer rule (Film soundtrack by one composer) is read only under "
            "Various Artists. A soundtrack some of whose releases credit Various Artists "
            "stays Various Artists either way. A soundtrack credited to several names with "
            "the song's act among them follows Soundtrack credited to several names or, split "
            "between one singer and one composer, Soundtrack of a singer and a composer; one "
            "credited to the act alone is the act's album (Soundtrack credited to the "
            "artist). " + _STAMP
        ),
        when_to_change=(
            "Choose Its own credit to group cast albums under their composers in Plex."
        ),
        safety=_SAFE,
    ),
    "album_choice_archival_score": SettingDetails(
        decides=(
            "An archival or expanded score the act issued long after the song's first soundtrack, "
            "such as Alan Silvestri's 2009 \"Back to the Future\" or Harold Faltermeyer's 2024 "
            '"Top Gun", can take the song from that soundtrack as the act\'s album, for Review. '
            "By default it does not. " + _RESEARCH
        ),
        options=(
            choice(
                "keep_original_soundtrack",
                "Keep the original soundtrack · Recommended",
                "A soundtrack album of the act issued Archival score after (Archival score "
                "after, 10) years or more after another official soundtrack of the song is "
                "not the act's album (the artist-soundtrack and mixed-credit soundtrack rules "
                "do not apply to it). The original soundtrack stays the proposal, with its "
                "own album artist, date and cover, marked a much later score album does not "
                "replace the original soundtrack, for Review.",
            ),
            choice(
                "artist_album",
                "Counts as the artist's album",
                "The later score album counts like any soundtrack credited to the act "
                "(Soundtrack credited to the artist, Soundtrack credited to an artist and "
                "Various Artists): it takes the song as a later artist album after a "
                "soundtrack debut, with the act as album artist, held for Review (a "
                "soundtrack debut, decades later).",
            ),
        ),
        default=(
            "Keep the original soundtrack: a score album issued decades later is an archival "
            "release, not the album the song came out on."
        ),
        example=(
            "Alan Silvestri's music for \"Back to the Future\": first released on the film's 1985 "
            'soundtrack album (Various Artists); his own score album "Back to the Future" '
            'followed in 2009, 24 years later. With "Keep the original soundtrack" his track '
            'takes the 1985 soundtrack, album artist Various Artists; with "Counts as the '
            "artist's album\" it takes the 2009 score album, album artist Alan Silvestri, for "
            "Review."
        ),
        interactions=(
            "Archival score after sets how many years later an album is archival. Only a "
            "soundtrack the act can own is judged: one credited to the act alone (Soundtrack "
            "credited to the artist) or to the act and Various Artists (Soundtrack credited "
            "to an artist and Various Artists); with both off no soundtrack of the act is its "
            "album anyway. " + _STAMP
        ),
        when_to_change=(
            "Choose Counts only for a library that prefers the composer's own score albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_archival_score_years": SettingDetails(
        decides=(
            "How many years after the song's original soundtrack (another official soundtrack "
            "album carrying the song) a soundtrack album credited to the act counts as an "
            "archival score under Archival score album. A score album issued this many years "
            "or more after the original is archival: it does not replace the original "
            "soundtrack. " + _RESEARCH
        ),
        options=(
            level(
                "1-9",
                "Even a score album a few years after the film's soundtrack is archival, so the "
                "original soundtrack stays the album more often.",
            ),
            level(
                "10", "A score album a decade or more after the original soundtrack is archival."
            ),
            level(
                "11-60",
                "Only much later score albums are archival; one within that many years counts "
                "as the act's album (Soundtrack credited to the artist) and takes the song.",
            ),
        ),
        default=(
            "10 years: the archival score albums this rule is meant for came 24 and 38 years after "
            "the films' soundtracks; a decade separates a film's own score releases from archival "
            "ones."
        ),
        example=(
            'Alan Silvestri\'s "Back to the Future" score album of 2009 came 24 years after the '
            '1985 soundtrack, Harold Faltermeyer\'s "Top Gun" score of 2024 38 years after the '
            "1986 one. At 10 both are archival and the songs keep the original soundtracks; at 25 "
            "Silvestri's 2009 album is no longer archival and counts as his album, while "
            "Faltermeyer's still is."
        ),
        interactions=(
            "Read only while Archival score album keeps the original soundtrack, and only for "
            "soundtracks credited to the act (Soundtrack credited to the artist, Soundtrack "
            "credited to an artist and Various Artists). " + _STAMP
        ),
        when_to_change=(
            "Raise it if score albums issued some years after a film should still count as the "
            "artist's album; lower it to keep the original soundtrack more often."
        ),
        safety=_SAFE,
    ),
    "album_choice_several_name_soundtrack_artist": SettingDetails(
        decides=(
            "The album artist of a soundtrack credited to several names, the song's act among them "
            "(The Last Emperor, credited to Ryuichi Sakamoto, David Byrne & Cong Su), when it is "
            "the song's original release. By default the album artist is Various Artists. "
            "MusicBrainz's credit names decide; for a recording from an older cache without "
            "separate credit names, an explicit list after the act's name (a comma, &, /) does. "
            + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists · Recommended",
                "Album artist Various Artists; the album, its date and cover stay the "
                "soundtrack's, for Review like every soundtrack original.",
            ),
            choice(
                "joint_credit",
                "The joint credit",
                "The whole credit is the album artist; the album, date and cover are the same.",
            ),
        ),
        default=("Various Artists: a soundtrack credited to several names is not one act's album."),
        example=(
            "Ryuichi Sakamoto's music for \"The Last Emperor\": first released on the film's "
            "soundtrack (1987), credited to Ryuichi Sakamoto, David Byrne & Cong Su. With "
            '"Various Artists" the album is "The Last Emperor" (1987), album artist Various '
            'Artists; with "The joint credit" the album artist is "Ryuichi Sakamoto, David '
            'Byrne & Cong Su".'
        ),
        interactions=(
            "The split-soundtrack rule (Soundtrack of a singer and a composer) answers first "
            "for a soundtrack credited to one singer and one composer and split between his "
            "songs and the composer's score (The Electric Horseman, 1979: Willie Nelson / "
            "Dave Grusin): by default the track's own act is the album artist. A credit that "
            'may name the act\'s own band or several names ("Prince and The Revolution" in an '
            "old cache) keeps the credit and is marked soundtrack credit may name one act or "
            "several, for Review. Credits that do not name the song's act follow Soundtrack "
            "credited to composers and Film soundtrack by one composer. " + _STAMP
        ),
        when_to_change=("Choose The joint credit to keep a co-composed score under its composers."),
        safety=_SAFE,
    ),
    "album_choice_mixed_credit_soundtrack": SettingDetails(
        decides=(
            "Whether a soundtrack MusicBrainz credits to the song's act on some releases and to "
            "Various Artists on others counts as that act's album for the act's own songs (The "
            "Bodyguard: Whitney Houston on the US release, Various Artists elsewhere). By default "
            "it does, for the act's songs only. " + _RESEARCH
        ),
        options=(
            choice(
                "lead_artist_album",
                "The lead artist's album for her songs · Recommended",
                "The act's songs take the soundtrack as her album, with its title and date and the "
                "act as album artist, marked soundtrack credited to the artist and to Various "
                "Artists counts as the artist's album; that marker always holds it for Review. The "
                "other singers' songs on it stay Various Artists.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "The soundtrack is a Various Artists soundtrack for every song, the act's "
                "included, and the usual soundtrack rules apply to her songs: a single "
                "provably released before it takes the song (Lead single before its "
                "soundtrack), a later studio album too (Soundtrack or compilation original), "
                "otherwise the soundtrack under Various Artists.",
            ),
        ),
        default=(
            "The lead artist's album: where MusicBrainz credits the act on the soundtrack, the "
            "act's own songs on it are the act's album."
        ),
        example=(
            'Whitney Houston "I Will Always Love You": "The Bodyguard" soundtrack '
            "(1992-11-17) is credited to Whitney Houston on its US release and to Various "
            'Artists on others. With "The lead artist\'s album for her songs" the album is '
            '"The Bodyguard" (1992), album artist Whitney Houston, for Review, while Lisa '
            "Stansfield's \"Someday (I'm Coming Back)\" on it keeps Various Artists; with "
            '"Various Artists" her song is a Various Artists soundtrack song too, and her '
            "single, out two weeks earlier, takes it by the lead-single rule (Lead single "
            "before its soundtrack) where MusicBrainz dates it so."
        ),
        interactions=(
            "Because MusicBrainz disagrees with itself, the choice is always confirmed in "
            "Review. Archival score album applies here too. A soundtrack credited to the act "
            "on every release follows Soundtrack credited to the artist; one split between "
            "one singer's songs and one composer's score follows the split-soundtrack rule "
            "(Soundtrack of a singer and a composer), which likewise gives each track its own "
            "act as album artist. " + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists to keep such soundtracks under Various Artists in Plex."
        ),
        safety=_SAFE,
    ),
    "album_choice_edit_album": SettingDetails(
        decides=(
            "Which album a radio, single or other edit of a song takes. By default an edit takes "
            "its song's original (parent) album, the album the full-length song first appeared on, "
            "with that album's date, once the song itself is proven on that album (not only on a "
            "later deluxe or reissue edition). Research reads it (a catalog's proof of the song "
            "lifts the later-edition rule), the accuracy engine reads it (a longer studio "
            "recording of the song stays in the file's version group) and so does Full Auto (an "
            "exact original-year store album track proves the album for an edit). Every interface "
            "reads the same saved setting."
        ),
        options=(
            choice(
                "parent_album",
                "The song's original album · Recommended",
                "An edit is proposed and written with the album the song comes from, its title, "
                "original date and album artist, like the full-length track. Full Auto may write "
                "it with its usual proof, an original-year store album track of the song counting "
                "whatever the edit's length.",
            ),
            choice(
                "exact_version",
                "Only an album that carries the edit itself",
                "The album version no longer stands in for the edit: a catalog's proof of the song "
                "does not lift the later-edition rule, the accuracy engine treats the longer album "
                "recording as another version, so the edit's own releases (often its single) lead, "
                "and Full Auto leaves for Review a proposal research identified through the edit's "
                "own recording.",
            ),
        ),
        default=(
            "The song's original album: an edit is the same song cut shorter, so it belongs with "
            "the full-length song's album."
        ),
        example=(
            'The Doors "Light My Fire": the 7:06 album track first appeared on "The Doors" '
            "(January 1967); the 2:52 single edit came out in April 1967. A file of the single "
            'edit takes "The Doors" (1967) with "The song\'s original album"; with "Only an '
            'album that carries the edit itself" it takes "The Doors" only where the album\'s '
            "own editions carry the 2:52 recording, otherwise the edit's own releases lead and the "
            "album waits for Review."
        ),
        interactions=(
            "A longer or unedited take is no edit: the longer-take rule (Longer take) gives "
            'it its own first release (Marvin Gaye "I Heard It Through the Grapevine": the '
            '5:02 take first on "The Big Chill", 1983, not "In the Groove", 1968, which has '
            "the 3:15 track). Later edition is the rule a catalog's proof lifts under the "
            "default; Version identity and its length tolerance decide which recordings are "
            "the file's version. Also research's: a value other than the default adds an "
            "album-choice segment to the research stamp, so unsettled research runs again. "
            "Bound into the Full Auto preview when not the default, so changing it "
            "invalidates a pending confirmation ID."
        ),
        when_to_change=(
            "Choose Only an album that carries the edit itself to keep edits off their parent "
            "albums unless the edit itself is on the album."
        ),
        safety=_SAFE,
    ),
    "album_choice_fingerprint_edit": SettingDetails(
        decides=(
            "Whether research accepts a song onto its parent album when the file is an edit of "
            "the album track (a music video's intro or outro, a single's shorter version) and the "
            "evidence agrees: AcoustID matches the file at 0.90 or more to a recording of the "
            "song whose length is the file's, two catalogs (MusicBrainz and Apple Music, Deezer, "
            "Wikidata or Discogs) name the album for the act, and the album track's length "
            "differs from the file's by no more than an edit does (the file at least half as "
            "long, or at most two minutes and 60 % longer). Before, such a proposal was held for "
            'its length ("original-album reference duration differs") however strong the '
            "evidence."
        ),
        options=(
            choice(
                "parent_album",
                "Accept it on the parent album · Recommended",
                "The parent-album proposal leads without the length and era holds, takes the "
                "fingerprint's score as its recording confidence and says why in its evidence "
                "(the AcoustID score, the catalogs, both lengths); Full Auto treats it as an edit "
                "on its parent album (Edit's album).",
            ),
            choice(
                "review",
                "Hold it for Review",
                "The proposal keeps its length hold and waits for Review, as before.",
            ),
        ),
        default=(
            "Accept it on the parent album: the rules on radio and single edits give an edit "
            "its song's parent album and date, and a single later released on an album takes "
            "that album."
        ),
        example=(
            'Aztec Camera "Oblivious (Official Video) (REMASTERED)": AcoustID matches the file at '
            "0.98 to the remastered recording, found only on compilations; Apple Music and "
            'Discogs name "High Land, Hard Rain" (1983) as its album, whose track runs 20 s '
            "shorter than the video. With the default the album is proposed and accepted; with "
            "Hold it for Review it waits for a reviewer."
        ),
        interactions=(
            "Edit's album still decides whether an edit takes its parent album at all: with "
            "Only an album that carries the edit itself, Full Auto leaves such a proposal for "
            "Review. Also research's: a value other than the default adds an album-choice "
            "segment to the research stamp, so unsettled research runs again."
        ),
        when_to_change="Choose Hold it for Review to approve every edit's album yourself.",
        safety=_SAFE,
    ),
    "full_auto_single_only_automatic_last_year": SettingDetails(
        decides=(
            "A single-only original dated after this year waits for Review instead of an automatic "
            'write, so at 1966 Bobby Helms\' 1957 "Jingle Bell Rock" may be written while Taylor '
            'Swift\'s 2009 "Crazier" waits. Under the singles rule (Single later on an album) a '
            "song that never reached an album takes its single as the album, with the single's "
            "date. Before LPs a single was the usual home of a song, so a pre-LP single-only "
            "proposal is safe to write; a later one may hide an album research missed, so it waits "
            "for Review. Full Auto reads it on every route, the Discogs release proof's included; "
            "research does not."
        ),
        options=(
            level("1900-1965", "Fewer single-only originals are automatic: only up to that year."),
            level(
                "1966",
                "The end of the pre-LP era: singles up to 1966 are automatic, later ones wait for "
                "Review.",
            ),
            level("1967-2100", "Later single-only originals are automatic too, up to that year."),
        ),
        default=(
            "1966, the end of the pre-LP era: until then a single was the usual home of a song, so "
            "a single-only original of those years rarely hides an album."
        ),
        example=(
            'Bobby Helms "Jingle Bell Rock" (the Decca single of 1957, kept as its album by the '
            "much-later-album rule): 1957 is before 1966, so Full Auto may write the single as the "
            'album when the other conditions hold. Taylor Swift "Crazier" (the single of 2009, '
            "kept by the lead-single rule) waits for Review at 1966 and becomes automatic only at "
            "2009 or later."
        ),
        interactions=(
            "Only proposals research marked as the original single qualify, and only with a "
            "canonical MusicBrainz release, recording confidence 0.95 or more, and a current "
            "album that is a compilation or a Various Artists album (a file on an artist "
            "album is never moved to its single automatically). The rules that keep a single "
            "as the album feed it: the lead-single rule (Lead single before its soundtrack), "
            "the single-before-hits-collection rule (Single before a hits collection), the "
            "same-day rule (Single and soundtrack the same day) and the much-later-album rule "
            "(Album years after the single). B-side singles and singles whose order against a "
            "soundtrack is unproven are always Review. A Discogs-only single also needs "
            "Discogs-only proposals at automatic and is refused after this year "
            "(`discogs_release_proof_single_year`). Bound into the Full Auto preview when not "
            "the default, so changing it invalidates a pending confirmation ID."
        ),
        when_to_change=(
            "Raise it when your library's later singles were reviewed and found reliable; lower it "
            "to review more singles by hand."
        ),
        safety=(
            "Only the automatic route changes: every write still needs the preview, a verified "
            "backup and Undo, and a reviewer's approval is written as it stands."
        ),
    ),
}

__all__ = ["DETAILS"]
