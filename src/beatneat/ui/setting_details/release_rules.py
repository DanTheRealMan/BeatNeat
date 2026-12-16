"""Explanations of Settings > Naming: the release rules.

The library-curation rules for singles before hits collections, new recordings and remixes on an
act's collections, composer soundtracks, artist-credited compilations, singles named like albums,
EPs and flagged releases, and the Full Auto holds that keep a write to the file's own release and
recording, each a setting (``application/release_policy.AlbumChoicePolicy``,
``config.UserSettings``; docs/album-choice-rules.md). Every explanation says how its rule works,
each choice's effect on a track's album, album artist and date, one real example, and how it
combines with the neighbouring rules.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

# Shared sentences.
_RESEARCH = (
    "Deep Research applies it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); Review shows the proposals it makes and Full Auto works "
    "from them. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches again "
    "every track whose research is not settled under the new value; the default keeps the stamp. "
    "Not bound into the Full Auto preview."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)
_FULL_AUTO = (
    "Full Auto reads it when it approves a track (its own approval, the strong route, a "
    "byte-identical twin's values and a replayed automatic approval), and binds it into the "
    "preview when it is not the default. Review, Approve and Approve with my values are never "
    "refused by it."
)
_HELD = (
    "A held track is reported with its reason (`recovery_classification.reason`) and stays in "
    "Review; nothing of it is written. Approving it there writes it as approved."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_single_before_hits_collection": SettingDetails(
        decides=(
            "Which release becomes the album of a new song that the act released as a single "
            "shortly before its own hits collection carried it (the collection at most a year "
            "after the single), when no regular album of the act ever carried the song. "
            "Without this rule the hits collection would be the song's album, as the "
            "hits-collection debut rule (New song on a hits collection) makes it for a "
            "brand-new song that debuts on one. " + _RESEARCH
        ),
        options=(
            choice(
                "single",
                "The single · Recommended",
                "The act's single is the song's album, with its title, its date and the act "
                "as album artist, marked \"the act's single came out before its hits "
                'collection"; the hits collection is not proposed. Like every single no album '
                "carries, Full Auto writes it only up to Single-only song, automatic until "
                "(Single-only song, automatic until, 1966); a later single waits for Review.",
            ),
            choice(
                "hits_collection",
                "The hits collection",
                "The hits-collection debut rule's answer: the act's hits collection is proposed "
                "above the single as the song's album, with the collection's date and the act as "
                "album artist, marked \"brand-new song first released on the act's own hits "
                'collection". That mark always waits for Review, and the compilation holds keep a '
                "hits title away from Full Auto as well.",
            ),
        ),
        default=(
            "The single: the song first came out on the single; the collection only gathered it "
            "with the act's earlier hits."
        ),
        example=(
            'Paul Simon released "Slip Slidin\' Away" as a single in September 1977 and two '
            'months later on his hits collection "Greatest Hits, Etc." (November 1977); no '
            'studio album carries it. The single gives the album "Slip Slidin\' Away", dated '
            "1977-09, album artist Paul Simon, which waits for Review because 1977 is after 1966. "
            'The hits collection gives "Greatest Hits, Etc.", 1977-11, for Review. Santana\'s '
            '"Into the Night" (2007), a single before "Ultimate Santana", is the same case.'
        ),
        interactions=(
            "It decides only a song no regular album carries: a single later collected on the "
            "act's album takes that album (Single later on an album, Single later on an "
            "album). The hits collection takes effect only while New song on a hits "
            "collection is at its default, the hits collection; with that set to the single, "
            "the single stays either way. That setting still decides a song no single came "
            'before, and Single named like an album writes the single as "<title> (single)" '
            "when the act has an album of the same title. " + _STAMP
        ),
        when_to_change=(
            "Choose the hits collection to give such a song the collection, as the hits-collection "
            "debut rule does for a song no single came before."
        ),
        safety=_SAFE,
    ),
    "album_choice_collection_new_recording": SettingDetails(
        decides=(
            "Which album a new recording of a song gets when its first release was the act's own "
            "hits, re-recordings or box-set collection (a MusicBrainz Album of type Compilation "
            "credited to the act), while research would otherwise propose a later regular album "
            "that carried the same recording. It applies only to the recording the file's AcoustID "
            "fingerprint names, whose title, act and length agree with the file: a collection that "
            "reissued the original recording holds no new recording. " + _RESEARCH
        ),
        options=(
            choice(
                "collection",
                "That collection · Recommended",
                "The collection is proposed above research's later album as the song's album, with "
                'its date and the act as album artist, marked "new recording first released on '
                "the act's collection\". That mark always waits for Review, where a reviewer "
                "confirms the recording. When research found nothing else, the collection is the "
                "only proposal.",
            ),
            choice(
                "next_album",
                "The next regular album",
                "The collection does not count. Research proposes the next regular album that "
                "carried the recording, or its soundtrack or compilation original, as it ranks "
                "them; a recording no album carries may get no proposal.",
            ),
            choice(
                "review",
                "Both, for Review",
                "The collection is offered just below research's later album and every proposal is "
                "marked for Review, so a reviewer chooses; Full Auto writes none of them.",
            ),
        ),
        default=(
            "That collection: the collection is where the recording on the file first came out, so "
            "it is that recording's album."
        ),
        example=(
            "Scorpions recorded The Who's \"I Can't Explain\" for their 1989 hits collection "
            '"Best of Rockers \'n\' Ballads", its first release. That collection proposes "Best '
            "of Rockers 'n' Ballads\", 1989, album artist Scorpions, for Review; The next regular "
            "album ignores the collection and leaves research's later release first, if it found "
            "one; Both, for Review offers research's release with the collection beside it. Other "
            'examples are Nat King Cole\'s 1961 stereo "The Christmas Song", first released on '
            '"The Nat King Cole Story" (1961), and Nick Drake\'s "Black Eyed Dog" on the 1979 '
            'box set "Fruit Tree".'
        ),
        interactions=(
            "Album that collects hits still keeps a collection from counting as the album of "
            "the older recordings it gathers, and Flagged releases never demotes a collection "
            "a rule chose. New song on a hits collection decides a brand-new song; this "
            "setting decides a new recording of a song. The collection-remix rule (Remix on a "
            "hits collection) gives a remix first released on the act's hits collection that "
            "collection in the same way (Frankie Valli & The Four Seasons' 1988 remix of "
            '"December, 1963 (Oh, What a Night)", first on a 1988 hits collection). ' + _STAMP
        ),
        when_to_change=(
            "Choose the next regular album to keep collections out of the proposals, or Both, for "
            "Review to decide each case by hand."
        ),
        safety=_SAFE,
    ),
    "album_choice_film_composer_soundtrack_artist": SettingDetails(
        decides=(
            "When MusicBrainz names one composer for a song's original film soundtrack, such as "
            "Randy Newman for James and the Giant Peach, the default makes that composer album "
            "artist, and the proposal waits for Review. One name means a credit with one artist "
            "(MusicBrainz's credit names, or a credit without a joining word when an old cache "
            "kept no names); a soundtrack whose dated editions all credit the same one composer "
            "counts too, although an undated edition says Various Artists. It is read while "
            "Soundtrack credited to composers is at its default, Various Artists. " + _RESEARCH
        ),
        options=(
            choice(
                "composer",
                "The composer · Recommended",
                'The composer or music-director act is the album artist, marked "film soundtrack '
                "credited to one composer\". When nothing in the soundtrack's titles or the file's "
                'album tells a film from a stage show, it is also marked "soundtrack may be a '
                "film's or a stage show's\" for Review. A credit that may name one composer or "
                'several (an old cache\'s "Menken & Ashman") stays Various Artists, marked for '
                "Review. As a soundtrack original the proposal waits for Review either way.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "Every soundtrack credited to someone other than the song's singer takes "
                "album artist Various Artists (the composer-soundtrack rule, Soundtrack "
                "credited to composers).",
            ),
        ),
        default=(
            "The composer: this narrows the composer-soundtrack rule (Soundtrack credited to "
            "composers), because a film's score album is its composer's album while a stage "
            "cast album is not."
        ),
        example=(
            "MusicBrainz credits the soundtrack of James and the Giant Peach (1996) to Randy "
            'Newman, while its song "My Name Is James" is sung by Paul Terry. The composer gives '
            "that song the soundtrack as its album with album artist Randy Newman; Various Artists "
            "gives album artist Various Artists. The same goes for Jatin-Lalit on the title song "
            "of Kuch Kuch Hota Hai (1998), sung by Udit Narayan and Alka Yagnik, and for Alan "
            "Menken on Home on the Range (2004)."
        ),
        interactions=(
            "Stage cast albums (Broadway, West End, cast recording, highlights from ... in "
            "their titles or the file's album) stay Various Artists either way (the "
            "composer-soundtrack rule), also when MusicBrainz credits them to the composer "
            "(Les Miserables), and credits of several names stay Various Artists (Soundtrack "
            "credited to several names, Soundtrack credited to several names). Soundtrack "
            "credited to composers set to its own credit gives every such soundtrack its "
            "credit before this setting is read. A soundtrack credited to the singer who "
            "performs the song is the singer's album (Soundtrack credited to the artist, "
            "Soundtrack credited to the artist), and the split-soundtrack rule (Soundtrack of "
            "a singer and a composer) gives a soundtrack credited to one singer and one "
            "composer the singer as album artist of his songs and the composer of the score "
            "tracks (The Electric Horseman, 1979: Willie Nelson and Dave Grusin). " + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists to file every soundtrack credited to someone other than its "
            "singer under Various Artists."
        ),
        safety=_SAFE,
    ),
    "album_choice_artist_credited_compilation": SettingDetails(
        decides=(
            "The album artist of a label compilation (a MusicBrainz Compilation that is no "
            "soundtrack) that is a song's original release, because no album of the act carries "
            "the song, when MusicBrainz credits the compilation to one artist (alone, or on some "
            "releases beside Various Artists) and that artist is the song's primary artist, also "
            "as the first credited artist of a duet. The other acts' songs on it are not changed. "
            + _RESEARCH
        ),
        options=(
            choice(
                "artist_album",
                "The artist · Recommended",
                "The artist is the album artist of his own songs on the compilation, marked "
                '"compilation credited to the artist counts as the artist\'s album"; album and '
                "date stay the compilation's. As a compilation original the proposal waits for "
                "Review.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "The compilation's songs take album artist Various Artists, the credited artist's "
                "included.",
            ),
        ),
        default=(
            "The artist: a compilation a label releases under its star's name is filed with that "
            "star's albums in Plex."
        ),
        example=(
            '"Eminem Presents: The Re-Up" (2006), a label compilation MusicBrainz credits to '
            'Eminem on some releases and to Various Artists on others, first released "Jimmy '
            'Crack Corn" by Eminem & 50 Cent. The artist gives that song the album "Eminem '
            'Presents: The Re-Up", 2006, album artist Eminem; Various Artists gives album artist '
            "Various Artists. The songs of the other acts on it (Obie Trice, Stat Quo) stay "
            "Various Artists under both."
        ),
        interactions=(
            "A later regular album of the artist still takes the song (Soundtrack or "
            "compilation original, Soundtrack or compilation original). Featured-artist "
            "credit decides the duet's track artist, and Featured artist as album artist "
            "keeps a guest out of the album artist. A soundtrack credited to the artist is "
            "decided by Soundtrack credited to the artist instead. " + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists to file label compilations under Various Artists, whoever the "
            "label credits."
        ),
        safety=_SAFE,
    ),
    "album_choice_single_title_clash": SettingDetails(
        decides=(
            "The album tag of a single written as a song's album when the single's title equals "
            "the title of one of the act's albums, which Plex would merge with that album. It "
            "applies wherever research writes a single as the album: the song's own single, a "
            "B-side's single and a lead single, also a Discogs single. The act's albums are the "
            "MusicBrainz Album release groups credited to the act on the recordings research "
            "opened, and the catalogs' albums of the act. " + _RESEARCH
        ),
        options=(
            choice(
                "single_suffix",
                '"<title> (single)" · Recommended',
                'The album is written "<title> (single)", marked "single titled like the act\'s '
                'album, tagged as the single", so Plex keeps the single apart from the album. Its '
                "date, album artist and cover stay the single's, and Full Auto may write it "
                "exactly when it may write the single.",
            ),
            choice(
                "exact_title",
                "The exact title",
                "The single's exact title, which Plex files together with the album of the same "
                "name.",
            ),
        ),
        default=('"<title> (single)": a single never merges into the album it shares a name with.'),
        example=(
            'Green Day\'s B-side "Scumbag" was released on the 2000 single "Warning", named '
            'like the band\'s 2000 album "Warning". "<title> (single)" writes the album '
            '"Warning (single)", album artist Green Day, and Plex shows it apart from the album; '
            'The exact title writes "Warning", and Plex lists "Scumbag" among the album\'s '
            "tracks."
        ),
        interactions=(
            "An EP taken as a single's later album (EP after a single, EP after a single) "
            "keeps its own title. The rules that make a single the album decide first: Single "
            "before a hits collection, B-side before a soundtrack, Lead single before its "
            "soundtrack and the Discogs proof (Discogs release proof). " + _STAMP
        ),
        when_to_change=(
            "Choose the exact title when Plex is not used, or when a single and the album of its "
            "name should be one album there."
        ),
        safety=_SAFE,
    ),
    "album_choice_ep_later_album": SettingDetails(
        decides=(
            "By default an act's EP is proposed above the single with its own title and date and "
            'the act as album artist; The Honeydrippers\' "Sea of Love" gets the album "Volume '
            'One", 1984. Only an EP whose title does not name the song and that came out with or '
            "after the single counts: an EP titled for the song is the single itself, an EP "
            "before the single carried the song first, and an EP of the pre-LP era (up to 1966) "
            "from a later year than the single repackaged singles. " + _RESEARCH
        ),
        options=(
            choice(
                "ep_counts",
                "Counts as the album · Recommended",
                "The EP is proposed above the single with its own title and date and the act as "
                "album artist, marked \"the act's later EP counts as the single's album\", so the "
                "song is no single-only song any more. The EP carries the release confidence of a "
                "single-only original (0.45): Full Auto writes it only when its usual release "
                "proof holds, otherwise it waits for Review.",
            ),
            choice(
                "full_albums_only",
                "Full albums only",
                "Only an Album release group counts as the later album, so the single stays the "
                "song's album.",
            ),
        ),
        default=(
            "Counts as the album: an EP of new songs is the act's record, only shorter than an LP."
        ),
        example=(
            'The Honeydrippers released "Sea of Love" as a single in 1984 and on their EP '
            '"Volume One" (1984). Counts as the album gives the album "Volume One", 1984, '
            'album artist The Honeydrippers; Full albums only keeps the single "Sea of Love" as '
            "the album."
        ),
        interactions=(
            "Full albums come first: Single later on an album and Much later album decide "
            "them. The repackage rule (EP or budget LP of earlier releases) makes an EP or "
            "budget LP that only repackages recordings released earlier a compilation, never "
            "the song's album (Matt Monro's 1963 \"From Russia with Love\" EP); an EP with new "
            "recordings still counts under this setting. Single named like an album leaves an "
            "EP's title as it is. " + _STAMP
        ),
        when_to_change=(
            "Choose full albums only to keep a single as the album of a song whose only later "
            "record is an EP."
        ),
        safety=_SAFE,
    ),
    "album_choice_flagged_release_rank": SettingDetails(
        decides=(
            "Which of research's own proposals leads Review when the one Review would show "
            "first is flagged as not the song's original release while research also found "
            "another release of the same song by the same act. The flags: a bonus track of "
            "some editions or a later or regional edition (the bonus-track rule, Bonus-track "
            "album), a hits collection, a later Various Artists hits or series compilation, a "
            "remake, a materially later album, an album before the act's single, a mislinked "
            "tracklist, a catalog-only album, or a reissue or undated edition of an album "
            "whose dated original edition is also proposed. " + _RESEARCH
        ),
        options=(
            choice(
                "below_original",
                "Below an original research found · Recommended",
                "The best less flagged proposal of the same song by the same act leads, "
                'marked "leads because a flagged release ranked below it" for Review, and the '
                "flagged ones rank below it with less confidence; a later or undated edition "
                "yields to the dated original edition of its album. When the other release is "
                "the act's single, which Review would not show, it leads only against a "
                "severely flagged album dated after it (a hits collection, a remake, a much "
                "later album), marked \"the song's only albums are later collections, remakes "
                'or bonus editions" for Review. A collection chosen by the hits-collection '
                "debut rule (New song on a hits collection) or the new-recording rule (New "
                "recording on a collection) is never demoted.",
            ),
            choice(
                "research_order",
                "Research's order",
                "The flags only hold a proposal for Review; research's order stands, so the "
                "flagged release may stay first.",
            ),
        ),
        default=(
            "Below an original research found: otherwise hits collections, compilations, remakes "
            "and later editions can lead Review although research found the original release."
        ),
        example=(
            'Bo Diddley\'s "I\'m a Man" came out on a 1955 single; his 1958 LP "Bo Diddley" '
            "collected his earlier singles and is flagged as a hits collection. Below an original "
            "research found puts the 1955 single first, for Review, with the 1958 LP below it; "
            "Research's order leaves the LP first, held for Review by its flag."
        ),
        interactions=(
            "The flags hold their proposals from every Full Auto route under both values. "
            "Bonus-track album first decides an album that carries the song only as a bonus "
            "track, and the edition-only rule (Song only on an edition) gives a song whose "
            "only original release is such an edition, or the act's own collection, that "
            "release. Flagged proposals extends this order to releases on recordings research "
            "did not open. " + _STAMP
        ),
        when_to_change=(
            "Choose research's order only to compare with research's unadjusted ranking."
        ),
        safety=_SAFE,
    ),
    "album_choice_other_act_recording": SettingDetails(
        decides=(
            "What research does with a proposal of another act's recording, or of another song, "
            "than the file's tags and file name name, when the file's AcoustID fingerprint does "
            "not name that recording: a match found by the title alone, by a wrong file name or by "
            "wrong tags. A recording the fingerprint names, a file with a generic or no artist, "
            "and a composer's credit that starts with the file's artist are never treated so. "
            + _RESEARCH
        ),
        options=(
            choice(
                "review_only",
                "For Review only, below the file's own act · Recommended",
                "When the fingerprint names other recordings the match is dropped. Otherwise "
                "it is marked \"another act's recording of the song, not named by the file or "
                'its fingerprint", loses 0.35 of its overall confidence and ranks below every '
                "proposal of the file's own act and song; Full Auto never approves it "
                "(Another act or version, Another act or version).",
            ),
            choice(
                "as_ranked",
                "As research ranked it",
                "The match is ranked by its evidence like any recording, so it can lead Review and "
                "reach Full Auto's routes.",
            ),
        ),
        default=(
            "For Review only: a match on the title alone, a wrong file name or wrong tags is "
            "seldom the file's recording, and ranking it below the file's own act lets the right "
            "proposal lead Review far more often."
        ),
        example=(
            "A file of Seven Mary Three's \"Shelf Life\" was proposed as Northeast Party House's "
            '2020 song "Shelf Life", a match on the title alone. For Review only marks that '
            "proposal and ranks it below every Seven Mary Three proposal, or drops it when the "
            "fingerprint names Seven Mary Three's recording; As research ranked it can let the "
            "2020 song lead."
        ),
        interactions=(
            "Another act or version keeps the marked proposal away from Full Auto. The "
            "band-credit rule (Band's release, singer in the file) credits a singer's "
            'recording released by the band the singer belongs to (MusicBrainz "member of '
            "band\") to that band; that is the file's own recording, not another act's (Van "
            "Morrison's \"Baby Please Don't Go\" on the 1964 single of Them, Corey Taylor's "
            '"Bother" on Stone Sour\'s album). ' + _STAMP
        ),
        when_to_change=(
            "Choose as ranked only when the library's tags and file names are known to be "
            "unreliable, so that title matches are the better evidence."
        ),
        safety=_SAFE,
    ),
    "full_auto_proposal_without_release": SettingDetails(
        decides=(
            'By default a proposal missing its album or date is held, so a file of "Can You Feel '
            'the Love Tonight" without an album waits for a reviewer to give it "The Lion '
            'King" (1994). ' + _FULL_AUTO
        ),
        options=(
            choice(
                "review",
                "Leave it for Review · Recommended",
                "Nothing is approved: the track is held as `proposal_without_release`, with what "
                "is missing (the album or the date), and waits for Review.",
            ),
            choice(
                "identity_fields",
                "Write its confident title and artist",
                "The identity route approves the confident title and artist and keeps the file's "
                "album, date and cover, so a file without an album stays without one.",
            ),
        ),
        default=(
            "Leave it for Review: an identity-only write corrects the title and artist but leaves "
            "the track without its release, which then never gets one automatically."
        ),
        example=(
            'A file of Elton John\'s "Can You Feel the Love Tonight" has no album. An '
            'identity-only write would set only "Elton John" as its album artist and leave it '
            'without "The Lion King" (1994). Leave it for Review holds such a track as '
            "`proposal_without_release` (album missing) until a reviewer gives it its release; "
            "Write its confident title and artist writes title and artist and leaves the album "
            "empty."
        ),
        interactions=(
            "Byte-identical twin's values decides a twin whose write kept no album or date. "
            "Moderate evidence decides which confident fields Full Auto's other routes write; "
            "this setting only stops writes that leave a track without its release."
        ),
        when_to_change=(
            "Choose identity fields to let Full Auto correct titles and artists of files whose "
            "release research cannot name."
        ),
        safety=_HELD,
    ),
    "written_twin_checks": SettingDetails(
        decides=(
            "Which values written to a byte-identical twin (another file with the same audio "
            "bytes) a copy takes over automatically. Research carries a twin's written values only "
            "when they pass, and Full Auto approves a carried twin only when they still pass. "
            + _FULL_AUTO
        ),
        options=(
            choice(
                "todays_rules",
                "Only those today's rules accept · Recommended",
                "A twin's values, a reviewer's included, are carried only with an album and its "
                "date, without a hits or series compilation title, without a Various Artists album "
                "research did not find to be the song's original, and without research evidence "
                "that holds that release today (the fingerprint names another recording, a hits "
                "collection, a remake, a bonus track ...). Otherwise the copy is researched like "
                "any other file, or held as `written_twin_rule_conflict`.",
            ),
            choice(
                "as_written",
                "A reviewer's twin as it stands",
                "A reviewer's approval of the twin is followed whatever today's rules say. A Full "
                "Auto twin still passes the basic value checks: no value is a barcode, a "
                "placeholder or a file name, the values keep the version the copy's own tags, file "
                "name or research show, and a date the write kept from the file is not later than "
                "the written album's first release.",
            ),
        ),
        default=(
            "Only those today's rules accept: a twin's values may come from an answer made under "
            "older rules or by mistake, so a copy takes them over only when the current rules "
            "accept them."
        ),
        example=(
            'A reviewer approved a twin with the album "Ultimate Santana", Santana\'s 2007 hits '
            "collection. Under today's rules the copy does not take that album (a hits "
            "collection's title) and is researched on its own or held for Review; A reviewer's "
            'twin as it stands copies "Ultimate Santana" to it. A twin written with "Sounds of '
            'the Big Screen" (a 1997 Various Artists set) for a 1969 single is held the same way.'
        ),
        interactions=(
            "A reviewer's own approval of the copy itself is applied as it stands either way. "
            "Featured artist as album artist and Album artist of a related act apply to a "
            "twin's values too, and Proposal without a release to a twin that kept no album. "
            "Full Auto does not copy a twin researched under other album-choice settings "
            "(`written_twin_policy_changed`)."
        ),
        when_to_change=(
            "Choose as written to follow reviewers' twins approved under earlier rules."
        ),
        safety=_HELD,
    ),
    "album_artist_featured_credit": SettingDetails(
        decides=(
            'Whether a featured or "with" guest stays in the album artist that Apply and Full '
            "Auto write: the album artist that follows the written artist, and one research "
            'or a byte-identical twin carried. A joint credit ("Hall & Oates", "Dr. Hook & '
            "The Medicine Show\") names one act and is kept whole. A reviewer's own "
            "album-artist value (Approve with my values) is written as it stands."
        ),
        options=(
            choice(
                "primary_artist",
                "The primary artist only · Recommended",
                'The album artist is the credit\'s primary act without its "feat." or "with" '
                "guest; the track artist keeps the form Featured-artist credit gives it. Full "
                "Auto leaves for Review a byte-identical twin whose written album artist "
                "names a guest (`written_twin_rule_conflict`, rule featured_album_artist); "
                "approved in Review, the copy is written with the primary artist.",
            ),
            choice(
                "as_credited",
                "As credited",
                "The album artist follows the credit, guests included, so a featured track can "
                "become an album of a separate Plex artist.",
            ),
        ),
        default=(
            "The primary artist: Plex files albums by album artist, and a guest's name in it "
            "splits the act's albums."
        ),
        example=(
            'A byte-identical twin carried "Louis Armstrong Feat. The Commanders" as its album '
            'artist. The primary artist writes "Louis Armstrong"; As credited writes "Louis '
            'Armstrong Feat. The Commanders", a second Plex artist. Toby Keith\'s "Beer for My '
            'Horses", credited "Toby Keith with Willie Nelson", gets album artist Toby Keith '
            "the same way."
        ),
        interactions=(
            "Featured-artist credit decides the track artist. Byte-identical twin's values "
            "and Album artist of a related act judge the album artist this setting produces. "
            "Bound into the Full Auto preview when not the default."
        ),
        when_to_change="Choose as credited to file featured tracks under the whole credit.",
        safety=(
            "It changes only what an approved write puts in the album-artist tag, through the "
            "preview, a verified backup and Undo; a reviewer's own album-artist value is always "
            "written as it stands."
        ),
    ),
    "full_auto_album_artist_variant": SettingDetails(
        decides=(
            "By default a track Plex files under Jimi Hendrix but researched to The Jimi Hendrix "
            "Experience is held with both names, so the act's tracks are not split between two "
            "Plex artists. Names count as a related act when one name's words contain the "
            "other's, as with Bob Marley & The Wailers and Bob Marley, and the track's artist "
            "shares a word with both. " + _FULL_AUTO
        ),
        options=(
            choice(
                "review",
                "Leave it for Review · Recommended",
                "Nothing is approved: the track is held as `album_artist_variant` (with the "
                "planned and the current album artist), so the act's tracks are not split between "
                "two Plex artists; Review chooses the album artist.",
            ),
            choice("write", "Write it", "The planned album artist is written."),
        ),
        default=(
            "Leave it for Review: otherwise one track of an album can get another album artist "
            "than the one Plex files its sibling tracks under."
        ),
        example=(
            'A track of an album Plex files under "Jimi Hendrix" was researched to a release '
            'MusicBrainz credits to "The Jimi Hendrix Experience". Leave it for Review holds the '
            'write as `album_artist_variant`; Write it writes "The Jimi Hendrix Experience", and '
            "Plex then lists that track under a second artist."
        ),
        interactions=(
            'A spelling of the same name (case, "The", "&") is no related act: it converges '
            "to the canonical spelling instead (Artist name spelling, Artist name spelling). "
            "Various Artists, an unknown album artist and a kept album are never compared, "
            "and names without a shared word are not detected, so a singer's band under the "
            "band-credit rule (Band's release, singer in the file) is left to that rule's own "
            "Review. Featured artist as album artist decides the planned album artist first."
        ),
        when_to_change=(
            "Choose Write it once the act's Plex artist is the name research uses, or to let Full "
            "Auto move tracks to the act's full name."
        ),
        safety=_HELD,
    ),
    "full_auto_identity_mismatch": SettingDetails(
        decides=(
            "What Full Auto does with a proposal of another recording than the file's: one "
            "research marked as another act's or song's recording (Another act's recording), "
            "one whose act or song the file name contradicts while the fingerprint does not "
            "name it (a numbered name, or a name of several parts none of which names the act "
            "or the song), and one whose title names another performance than the file's "
            "title and name (instrumental, karaoke, live, demo, acoustic, rehearsal, outtake, "
            "unplugged ...). A byte-identical twin's values are judged by their own checks. "
            + _FULL_AUTO
        ),
        options=(
            choice(
                "review",
                "Leave it for Review · Recommended",
                "Nothing is approved: the track is held as `proposal_names_another_act` or "
                "`proposal_names_another_version`, and a saved automatic approval of such a "
                "proposal is not replayed either.",
            ),
            choice(
                "write_confident_fields",
                "Write its confident fields",
                "Full Auto's usual routes decide such a proposal like any other.",
            ),
        ),
        default=(
            "Leave it for Review: otherwise Full Auto could write another act's recording, or an "
            "instrumental, for the file."
        ),
        example=(
            'A file of The Police\'s "Wrapped Around Your Finger" (the vocal track of '
            'Synchronicity, 1983) was researched to a recording titled "Wrapped Around Your '
            'Finger (instrumental)": Leave it for Review holds it as '
            '`proposal_names_another_version`. "08 The Clovers - Love Potion Number Nine.mp3", '
            "researched as Jewel Akens' recording, is held as `proposal_names_another_act`. Write "
            "its confident fields lets Full Auto's routes write both."
        ),
        interactions=(
            "Another act's recording marks the proposals this setting holds. A recording the "
            "fingerprint names is never held for its file name. A proposal that the "
            "band-credit rule (Band's release, singer in the file) credits to the singer's "
            "band (Them for Van Morrison) waits for Review by that rule's own mark, whatever "
            "this setting says. Placeholder titles hold a match made on a title such as "
            '"Track01".'
        ),
        when_to_change=(
            "Choose to write only for comparison: such writes usually put another recording's "
            "values on the file."
        ),
        safety=_HELD,
    ),
}
