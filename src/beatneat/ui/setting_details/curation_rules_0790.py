"""Explanations of Settings > Naming: debut best-ofs, credits, titles, ensembles and dates.

The library-curation rules for a debut LP titled as a best-of, a file name and tags that name two
acts, a multi-artist credit's order, regional and retitled album titles, charity ensembles, a
Various Artists soundtrack's lead act, the credited artists' albums, an album edition after a
soundtrack debut, the release-date sources, singles and soundtracks the day cannot order, concept
albums, duets on two same-day albums, solo singles tagged as the band, uncontradicted precise
dates, library-copy fingerprints, library twins' album titles and a band's preferred spellings.
Each is the default of a setting (``application/release_policy.AlbumChoicePolicy``;
docs/album-choice-rules.md). The preferred-spelling rule is ``artist_name_preferred_spellings``
(the artist-name authority); the cover-country rule ``artwork_original_country_front`` is in
artwork.py.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_RESEARCH = (
    "Deep Research reads it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches every "
    "track whose research is not settled under the new value; the default keeps the stamp. "
    "Saved research of an older research version is researched again only where these rules "
    "can change its result; Deep Research on a path applies them to any track."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_debut_best_of_album": SettingDetails(
        decides=(
            "An act's debut LP that MusicBrainz types as a compilation, such as \"The Best of the "
            'Sir Douglas Quintet" (1965), can become the album, for Review, of its new tracks '
            'and the singles it collected. An Album group typed Compilation, or titled "The Best '
            'of ..." or "Greatest Hits", is otherwise a collection and never the song\'s album, '
            "so the album tracks of such a debut would find no album at all. Research recognises "
            "a debut: the act's official Album under a best-of title, credited to the act, with "
            "no other album of the act dated earlier among the opened recordings, whose earliest "
            "edition's tracks are new (one cached MusicBrainz browse: none first released more "
            "than a year before the LP, its lead singles aside), and no release of the file's own "
            "song more than a year earlier. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_album",
                "The act's album · Recommended",
                "The debut LP ranks as the act's album under its own title, marked the act's "
                "debut LP, titled as a best-of collection, is its album, which waits for "
                "Review (MusicBrainz's Compilation type is set aside on the act's release "
                "history alone). Its singles collected on it within the singles window take "
                "it too (the singles rule, Single later on an album).",
            ),
            choice(
                "compilation",
                "A compilation",
                "A best-of title or a Compilation type keeps the LP from being the act's "
                "album; its songs take their singles, the act's collection under the "
                "hits-collection debut rule (New song on a hits collection) for Review, or "
                "nothing.",
            ),
        ),
        default=(
            "The act's album: a debut LP of new recordings is the act's first album, whatever its "
            "title says (as with The Best of the Sir Douglas Quintet)."
        ),
        example=(
            '"The Best of the Sir Douglas Quintet" (1965) was the band\'s first LP, with "She\'s '
            'About a Mover" and new album tracks; MusicBrainz types it Album + Compilation. With '
            'The act\'s album the LP track "In Time" takes "The Best of the Sir Douglas '
            'Quintet" (1965), for Review; with A compilation it finds no album proposal. A '
            "best-of LP of an act's earlier hits (their singles came out years before) is never a "
            "debut."
        ),
        interactions=(
            "Album that collects hits and New song on a hits collection decide the act's real "
            "collections; this rule only lifts a debut. Full Auto's compilation holds "
            "(Compilation albums) and this rule's mark keep the proposal in Review. " + _STAMP
        ),
        when_to_change=(
            "Choose A compilation to keep every best-of title out of album proposals, for a "
            "library that files such debuts under the act's later studio albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_name_tag_artist_conflict": SettingDetails(
        decides=(
            'Which act a file is when its "Artist - Title" file name and its artist tag name '
            "different acts for the same song and no AcoustID match of its fingerprint tells which "
            "recording the audio is. Research reads it once per track, before its searches. "
            + _RESEARCH
        ),
        options=(
            choice(
                "evidence",
                "Decide from the evidence · Recommended",
                "One MusicBrainz search per act compares the file's length with each act's "
                "recordings of the title; the act with a recording within 4 seconds (or 3 percent) "
                "of the file while the other act's nearest recording is more than three times as "
                "far is the file's act. Its proposals lead, marked the file's length chose between "
                "the acts its name and tags give; when the tags' act wins research searches it "
                "first and drops the other act's recordings. When the lengths do not decide, every "
                "proposal is marked the file name and the tags name different acts; Review "
                "decides.",
            ),
            choice(
                "review",
                "Hold it for Review",
                "Research follows the file name, searching only its act, and every proposal is "
                "marked the file name and the tags name different acts; Review decides, so Full "
                "Auto never writes it.",
            ),
            choice(
                "tags",
                "Follow the tags",
                "The tags decide: research takes the tagged act as the file's (the file name is "
                "never read or renamed), searches it first and drops the other act's recordings.",
            ),
        ),
        default=(
            "Decide from the evidence: the file's length and other features, compared with each "
            "act's MusicBrainz recordings of the title, pick the matching act."
        ),
        example=(
            '"George Jones - The Race Is On.mp3" tagged Jack Jones runs 2:05. George Jones\'s '
            "1964 recording runs 2:05, Jack Jones's 2:31, so Decide from the evidence proposes "
            "George Jones's single, marked; a 2:31 file would take Jack Jones's. With Hold it for "
            "Review the file name's George Jones leads and waits for a reviewer; with Follow the "
            "tags Jack Jones's recording leads."
        ),
        interactions=(
            "Only when no AcoustID match exists: a fingerprint that names a recording decides "
            "first (Fingerprint against the file name). Full Auto still leaves a file whose "
            "name and tags disagree for Review unless the fingerprint confirms the proposal "
            "(`filename_names_another_act_than_tags`); the evidence orders the proposals a "
            "reviewer sees. " + _STAMP
        ),
        when_to_change=(
            "Choose Hold it for Review to look at every such file by hand, or Follow the tags for "
            "a library whose tags are reliable and whose file names are not."
        ),
        safety=_SAFE,
    ),
    "album_choice_duet_credit_order": SettingDetails(
        decides=(
            "The order of the artists in a duet's or any multi-artist credit: the order the "
            "release credits them in, or the order the file's tags give. MusicBrainz's recording "
            "credit, the release's credit and the file's tags can order the same artists "
            "differently, and a write in another order than the tags' otherwise counts as a "
            "re-credit that Full Auto locks. " + _RESEARCH
        ),
        options=(
            choice(
                "release_credit",
                "The release's order · Recommended",
                "A proposal whose release credits the same artists in another order than the "
                "recording takes the release's order, marked credit written in the release's order "
                "of the artists; Full Auto writes the same artists in another order as a spelling, "
                "not a re-credit.",
            ),
            choice(
                "tag_order",
                "The tags' order",
                "Every proposal naming the file's artists in another order takes the tags' order, "
                "marked credit written in the file's order of the artists.",
            ),
        ),
        default=(
            "The release's order: the release's credit order is how the release itself presents "
            "its artists."
        ),
        example=(
            'A file tagged "George Michael & Elton John" from a single MusicBrainz credits '
            '"Elton John & George Michael": with The release\'s order the proposal and the write '
            'say "Elton John & George Michael"; with The tags\' order, "George Michael & Elton '
            "John\". A credit with other names than the tags' is no reordering and follows the "
            "other rules."
        ),
        interactions=(
            "Featured-artist credit drops a featured guest first; the album artist follows "
            "the written artist (the duet rule's primary artist, Duet). Bound into the Full "
            "Auto preview when not the default. " + _STAMP
        ),
        when_to_change=(
            "Choose The tags' order when your library's credits follow its own convention "
            "(alphabetical, or the singer you listen for first)."
        ),
        safety=_SAFE,
    ),
    "album_choice_regional_title": SettingDetails(
        decides=(
            "Whether a file already written under another region's title of the same album keeps "
            "it. MusicBrainz files an album's regional editions in one release group and research "
            "proposes one title for all of them, so a twin written under the UK title would "
            "otherwise be rewritten to the US one. Research judges it when it names the proposal's "
            "album: the file's album tag is the title of editions of the same release group issued "
            "in countries none of the editions under research's title come from. " + _RESEARCH
        ),
        options=(
            choice(
                "keep_written",
                "Keep the written title · Recommended",
                "The proposal keeps the file's regional title, marked album title kept: written "
                "under another region's title, so the album, its date and its release stay "
                "research's while the title the library already uses stays.",
            ),
            choice(
                "rewrite_original",
                "Rewrite to the original",
                "The proposal takes research's title (the choice of the retitled-reissue "
                "rule, Retitled reissue), so a file written under another region's title is "
                "rewritten when its proposal is approved.",
            ),
        ),
        default=(
            "Keep the written title: library twins already written under another region's title "
            "are not rewritten, so the title the library already uses stays."
        ),
        example=(
            'An album issued in the UK as "Ten Years Gone" and in the US and on later reissues '
            'as "Highway Songs": a file tagged "Highway Songs" keeps it although the title '
            'rule chose the UK title, and with Rewrite to the original it becomes "Ten Years '
            'Gone". Another version\'s title ("As Clean as They Wanna Be") or a reissue series\' '
            "volume title is never a regional title."
        ),
        interactions=(
            "Retitled reissue chooses research's title first; this rule only keeps the file's "
            "own regional title. Only editions with a known country count. " + _STAMP
        ),
        when_to_change=(
            "Choose Rewrite to the original to give every copy of an album one title whatever "
            "region it came from."
        ),
        safety=_SAFE,
    ),
    "album_choice_retitled_reissue": SettingDetails(
        decides=(
            "Which title an album gets when its editions came out under more than one title (a "
            "retitled reissue in the same MusicBrainz release group). The original title does not "
            "always win: by default the title the album is generally known and issued under does. "
            "Research counts the official editions of the group that carry the file's recording, "
            "each title without its edition suffix, leaving out another version's title (clean, "
            "explicit, acoustic, live, remix ...) and a reissue series' volume title. " + _RESEARCH
        ),
        options=(
            choice(
                "best_known_title",
                "The title it is issued under · Recommended",
                "The title at least two editions and more editions than any other title carry, "
                "also more than the group's own title, marked album titled as it is generally "
                "known and issued; a tie or a single edition keeps MusicBrainz's group title.",
            ),
            choice(
                "original_title",
                "The original title",
                "The earliest dated edition's title, marked album titled as its original edition, "
                "whatever later editions are called.",
            ),
            choice(
                "group_title",
                "MusicBrainz's group title",
                "MusicBrainz's release-group title, unless the group's title is only the release's "
                "plus a deluxe suffix.",
            ),
        ),
        default=(
            "The title it is issued under: the title the album is generally known and issued under "
            "is the one its listeners look for."
        ),
        example=(
            'An album first issued in 1975 as "Ten Years Gone", reissued in 1976, 1984 and 1999 '
            'as "Highway Songs" (the last a Deluxe Edition): The title it is issued under gives '
            '"Highway Songs", The original title and MusicBrainz\'s group title "Ten Years '
            'Gone". An album with one title on every edition is never changed.'
        ),
        interactions=(
            "Another region's title then keeps a file's own regional title. An edition taken "
            "as the song's only release (the edition-only rule, Song only on an edition) or "
            "as the act's album after a soundtrack debut (the album-edition rule, Album "
            "edition after a soundtrack) keeps that edition's own title. " + _STAMP
        ),
        when_to_change=(
            "Choose The original title for a library that files every album under its first issue, "
            "or MusicBrainz's group title to follow MusicBrainz's naming exactly."
        ),
        safety=_SAFE,
    ),
    "album_choice_charity_ensemble": SettingDetails(
        decides=(
            "For a recording credited to a one-off gathering such as USA for Africa or Band Aid, "
            "the track artist stays the ensemble and this choice decides under which Plex artist "
            'it is filed. An album artist that follows the credit would file "We Are the World" '
            'under an artist "USA for Africa" beside the album\'s other artists. Research marks '
            "such proposals and Apply and Full Auto read it when they write the album artist (also "
            "for older saved research). The ensembles are a built-in list (USA for Africa, Band "
            "Aid and its successors, Artists United Against Apartheid, Hear 'n Aid, Ferry Aid, "
            "Voices That Care, Artists for Haiti ...) and Charity ensembles, more "
            "names. " + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists · Recommended",
                "The album artist is Various Artists, marked charity ensemble recording keeps "
                "album artist Various Artists; the track artist stays the ensemble.",
            ),
            choice(
                "ensemble",
                "The ensemble's name",
                'The album artist follows the credit ("USA for Africa").',
            ),
        ),
        default=(
            "Various Artists: a charity ensemble is a one-off gathering of many artists, so its "
            "recordings keep album artist Various Artists."
        ),
        example=(
            '"We Are the World" (1985), credited to USA for Africa: with Various Artists the '
            'artist is "USA for Africa" and the album artist "Various Artists", so Plex files '
            "the single under Various Artists; with The ensemble's name the album artist is \"USA "
            'for Africa". Band Aid\'s "Do They Know It\'s Christmas?" is judged the same way.'
        ),
        interactions=(
            "A reviewer's own album-artist value is written as it stands. Bound into the Full "
            "Auto preview when not the default. Plex's Various Artists items (Plex check: "
            "Various Artists albums) then keep such tracks under Various Artists. " + _STAMP
        ),
        when_to_change=(
            "Choose The ensemble's name to give each charity ensemble its own Plex artist."
        ),
        safety=_SAFE,
    ),
    "album_choice_charity_ensemble_names": SettingDetails(
        decides=(
            "More charity ensembles for the charity-ensemble rule (Charity ensembles), beside "
            "the built-in list: names that are also ordinary bands' (Northern Lights, "
            "Canada's 1985 ensemble) are left out of the list and can be added here. A credit "
            "is an ensemble's when its primary act (before a featured guest) is one of the "
            "names, compared without case, punctuation or diacritics. " + _RESEARCH
        ),
        options=(
            level("Empty", "Only the built-in list (the default)."),
            level(
                "Names",
                "Comma- or semicolon-separated names, 1-120 characters each, each named once, at "
                "most 64.",
            ),
        ),
        default="Empty: only the built-in list of charity ensembles.",
        example=(
            'Add "Northern Lights" to file "Tears Are Not Enough" (1985, Northern Lights) '
            "under album artist Various Artists; without it the credit is judged as an ordinary "
            "act's and the album artist follows it."
        ),
        interactions=(
            "Read only under Charity ensembles = Various Artists. Bound into the Full Auto preview "
            "when not empty. " + _STAMP
        ),
        when_to_change="Add an ensemble your library holds that the built-in list does not name.",
        safety=_SAFE,
    ),
    "album_choice_va_soundtrack_lead_act": SettingDetails(
        decides=(
            "Los Lobos' songs on La Bamba (1987), a soundtrack MusicBrainz credits only to Various "
            "Artists, can take it with album artist Los Lobos, for Review, while Brian Setzer's "
            '"Summertime Blues" keeps Various Artists. The mixed-credit soundtrack rule '
            "(Soundtrack credited to an artist and Various Artists) makes a soundtrack credited to "
            "the artist on some releases and Various Artists on others the artist's album; this "
            "rule extends it to a soundtrack whose every release says Various Artists. Research "
            "reads the tracks' own credits of the soundtrack's earliest release (one cached "
            "MusicBrainz release lookup, at most two a track); the act credited on the most "
            "tracks, at least two and a quarter of them and more than any other act, leads "
            "it. " + _RESEARCH
        ),
        options=(
            choice(
                "lead_act_album",
                "The lead act's album · Recommended",
                "For the lead act's songs the soundtrack ranks as the act's album, album artist "
                "the act, marked soundtrack credited to Various Artists counts as its lead act's "
                "album, which waits for Review as under the mixed-credit soundtrack rule; the "
                "other singers' songs keep Various Artists.",
            ),
            choice(
                "various_artists",
                "Various Artists for every song",
                "Such a soundtrack is a Various Artists original for every song, and no track "
                "credits are read.",
            ),
        ),
        default=(
            "The lead act's album: a soundtrack carried by one act's songs is that act's record "
            "for those songs, as with Buster, Two of a Kind and La Bamba."
        ),
        example=(
            "La Bamba (1987): MusicBrainz credits the soundtrack to Various Artists; Los Lobos "
            'play six of its nine tracks. Los Lobos\' "Ooh! My Head" takes "La Bamba" with '
            'album artist Los Lobos, for Review; Brian Setzer\'s "Summertime Blues" keeps Various '
            "Artists. Buster (1988) is Phil Collins's for his songs the same way."
        ),
        interactions=(
            "The mixed-credit soundtrack rule (Soundtrack credited to an artist and Various "
            "Artists) decides a soundtrack credited to the act on some releases; a stage cast "
            "album never has a lead act (Soundtrack credited to composers, Film soundtrack by "
            "one composer). A later artist album still takes the song under the "
            "soundtrack-original rule (Soundtrack or compilation original). " + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists for every song to keep soundtracks together under Various "
            "Artists, or to avoid the release lookups."
        ),
        safety=_SAFE,
    ),
    "album_choice_duet_credited_artist_album": SettingDetails(
        decides=(
            "Which credited artist's album takes a song credited to several artists whose "
            "primary (first-credited) artist has no album carrying it. The "
            "duet-without-primary-album rule (Duet without the primary artist's album) takes "
            "the second artist's album; this rule extends it to any credited artist's album, "
            "in credit order: the second artist's album first, else the third's, and so on. "
            "An album of an act the credit does not name never counts this way. " + _RESEARCH
        ),
        options=(
            choice(
                "any_credited_artist",
                "Any credited artist, in credit order · Recommended",
                "The earliest-credited artist with an album carrying the song gives it its album, "
                "with that artist as album artist (a later credited artist's album yields to an "
                "earlier one's whatever their dates), marked no earlier credited artist has an "
                "album carrying it; the next credited artist's album (the second artist's keeps "
                "the mark of the duet-without-primary-album rule).",
            ),
            choice(
                "second_artist_only",
                "The second artist only",
                "Only the second credited artist's album counts, as under the "
                "duet-without-primary-album rule alone; a third or later artist's album is not "
                "proposed this way.",
            ),
        ),
        default=(
            "Any credited artist, in credit order: every credited artist is the song's act, so the "
            "next credited artist's album is the song's album (\"Shake Ya Tailfeather\" takes "
            "Murphy Lee's \"Murphy's Law\")."
        ),
        example=(
            '"Shake Ya Tailfeather" (2003), credited to Nelly, P. Diddy & Murphy Lee: neither '
            "Nelly nor P. Diddy has an album carrying it, so Murphy Lee's \"Murphy's Law\" (2003) "
            "is its album, album artist Murphy Lee. With The second artist only, P. Diddy's album "
            "would be needed and the song keeps its single."
        ),
        interactions=(
            "Applies under Duet = the primary artist's, and beside Duet without the primary "
            "artist's album, whose choices (the album, the duet's single, Review) apply to "
            "every credited artist's album. " + _STAMP
        ),
        when_to_change=(
            "Choose The second artist only to keep songs off the albums of the third and later "
            "credited artists."
        ),
        safety=_SAFE,
    ),
    "album_choice_va_original_album_edition": SettingDetails(
        decides=(
            "A song first on a soundtrack or compilation that reached the act's album only on a "
            "later edition, at most Much later album years on, takes that edition's title and date "
            "or keeps the soundtrack. The soundtrack-original rule (Soundtrack or compilation "
            "original) gives a song that debuted on a soundtrack its first later artist album, but "
            "the late-edition limit (Later edition) keeps out an album that carries the recording "
            "only on editions years after its first release, and that album's first date also "
            "hides the soundtrack debut, so such songs would get no proposal. This rule lets "
            "research reach that edition under the general rules. " + _RESEARCH
        ),
        options=(
            choice(
                "album_edition",
                "The album edition · Recommended",
                "When the act's album carries the song only on a later edition, the song's "
                "earliest release is a soundtrack or compilation dated before that edition, "
                "and the edition came at most Much later album years after it, the edition is "
                "the song's album with its own title and date, marked song debuted on a "
                "soundtrack before this artist album and the act's album edition that added "
                "the song after its soundtrack debut.",
            ),
            choice(
                "original_editions_only",
                "Original editions only",
                "Only an album's original editions count (the late-edition limit, Later "
                "edition); the soundtrack or compilation stays the song's original, for "
                "Review (a late-edition album does not hide it).",
            ),
        ),
        default=(
            "The album edition: the edition that added the song is the act's first album carrying "
            "it, so it takes the song (Good Morning Beautiful takes Steve Holy's Blue Moon)."
        ),
        example=(
            'Steve Holy "Good Morning Beautiful": first on the Angel Eyes soundtrack (May 2001), '
            'then on the 2002 reissue of his 2000 album "Blue Moon". With The album edition the '
            'song takes "Blue Moon" (2002); with Original editions only it keeps the Angel Eyes '
            "soundtrack under Various Artists, for Review."
        ),
        interactions=(
            "Read only under Soundtrack or compilation original = the first artist album. "
            "Later edition sets which editions are later ones. The edition-only rule (Song "
            "only on an edition) decides a song with no soundtrack debut. " + _STAMP
        ),
        when_to_change=("Choose Original editions only to keep such songs on their soundtrack."),
        safety=_SAFE,
    ),
    "album_choice_date_source_order": SettingDetails(
        decides=(
            "Which source's release date wins when MusicBrainz and the catalogs (Wikipedia's data "
            "through Wikidata, Discogs, Apple Music, Deezer) date the album differently. By "
            "default MusicBrainz wins, and the order is a setting. " + _RESEARCH
        ),
        options=(
            level(
                "musicbrainz, catalog_consensus (default)",
                "MusicBrainz's own date of the album wins any disagreement, marked release date "
                "from the first source of the date-source order, with the precision the catalogs "
                "of its year corroborate (a catalog that disagrees on the month or day reduces "
                "nothing); a date that is not MusicBrainz's falls to the catalogs' consensus.",
            ),
            level(
                "catalog_consensus",
                "Two or more catalogs agreeing on one nearby year win over MusicBrainz; any other "
                "disagreement holds the date for Review (catalog original-date conflict).",
            ),
            level(
                "Any order",
                "Comma-separated sources, each once: musicbrainz, catalog_consensus, discogs, "
                'wikidata ("wikipedia" is accepted), apple ("itunes"), deezer. The first that '
                "dates the album wins; a disagreement no listed source settles waits for Review. "
                "Empty: every disagreement waits for Review.",
            ),
        ),
        default=(
            "musicbrainz, catalog_consensus: when Wikipedia (or another source) and MusicBrainz "
            "disagree on a release date, MusicBrainz wins; a date MusicBrainz lacks falls to the "
            "catalogs' consensus."
        ),
        example=(
            "ZZ Top's Tejas: MusicBrainz and Apple say 1976-11-29, Wikipedia's data 1977-01 and "
            "Discogs 1977. With the default the date is 1976-11-29 (Apple confirms the day); with "
            'catalog_consensus the date conflict waits for Review; with "wikidata, musicbrainz" '
            "the date would be 1977-01."
        ),
        interactions=(
            "Full Auto writes a date research settled like any other; a held date conflict "
            "still holds an album change (Moderate evidence). A reused proposal's date (an "
            "earlier run's) keeps the catalogs' rule. " + _STAMP
        ),
        when_to_change=(
            "Put catalog_consensus first, or alone, to let agreeing catalogs correct MusicBrainz, "
            "or a catalog first to trust its dates over MusicBrainz's."
        ),
        safety=_SAFE,
    ),
    "album_choice_unordered_single_soundtrack": SettingDetails(
        decides=(
            "Which release a song gets when the act's single titled for it and a soundtrack "
            "carrying it cannot be ordered by the day: both dated to the same month, or one "
            "to the month and the other to a day of that month. The lead-single rule (Lead "
            "single before its soundtrack) and the same-day rule (Single and soundtrack the "
            "same day) order a single before or on the soundtrack's day; such a tie would "
            "otherwise wait for Review with both offered. A tie of the year alone cannot be "
            "proposed either way and still waits for Review. " + _RESEARCH
        ),
        options=(
            choice(
                "soundtrack",
                "The soundtrack · Recommended",
                "The soundtrack leads as the song's original, marked the single and the soundtrack "
                "cannot be ordered by the day; the soundtrack counts first, with the album artist "
                "the soundtrack rules give it; a soundtrack original always waits for Review. The "
                "single stays offered below it.",
            ),
            choice(
                "review",
                "Both, for Review",
                "Both are offered, the soundtrack first, each marked the single and the soundtrack "
                "cannot be ordered by date.",
            ),
        ),
        default=(
            "The soundtrack: a tie the day cannot break is decided rather than left open, and the "
            "soundtrack counts first (Sweet Freedom goes to Running Scared)."
        ),
        example=(
            'Michael McDonald "Sweet Freedom": MusicBrainz dates the single to June 1986 and the '
            'Running Scared soundtrack to 1986-06-27. With The soundtrack the song takes "Running '
            'Scared" (album artist Various Artists, for Review); with Both, for Review, a '
            "reviewer chooses."
        ),
        interactions=(
            "Same-day pairs (two full dates) follow the same-day rule (Single and soundtrack "
            "the same day); a single provably first follows the lead-single rule (Lead single "
            "before its soundtrack). A concept album (Concept albums) is ordered against a "
            "single like a soundtrack. " + _STAMP
        ),
        when_to_change="Choose Both, for Review to decide each such pair by hand.",
        safety=_SAFE,
    ),
    "album_choice_concept_album": SettingDetails(
        decides=(
            "An official Album whose credit names two or more writers but not the song's "
            "performer, such as Chess (1984), can be its songs' original release under Various "
            "Artists or its writers, or never be proposed. The composer-soundtrack rule "
            "(Soundtrack credited to composers) keeps cast albums under Various Artists; by "
            "default this rule treats concept albums like them. Research orders it against the "
            "act's single like a soundtrack. " + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists, like a cast album · Recommended",
                "The concept album is the song's original release with album artist Various "
                "Artists, marked concept album credited to its writers, kept like a cast album (a "
                "soundtrack or compilation original, for Review); a single that came first keeps "
                "the song (the lead-single and same-day rules).",
            ),
            choice(
                "release_credit",
                "The album's own credit",
                'The same, with the album\'s credit ("Benny Andersson, Tim Rice & Björn Ulvaeus") '
                "as album artist.",
            ),
            choice(
                "not_counted",
                "Not counted",
                "Another act's album that does not count and is never proposed; its songs take "
                "their singles or nothing.",
            ),
        ),
        default=(
            "Various Artists, like a cast album: a concept album or rock opera is a work sung by a "
            "cast of singers, like a cast album (Chess, the 1970 Jesus Christ Superstar)."
        ),
        example=(
            "Chess (1984), credited to Benny Andersson, Tim Rice & Björn Ulvaeus: Murray Head's "
            '"Pity the Child" (no single) takes "Chess", album artist Various Artists, for '
            'Review; "One Night in Bangkok" takes Chess too when its single came later, its '
            "single when the single came first. With Not counted they take their single or nothing."
        ),
        interactions=(
            "Cast albums typed Soundtrack follow the composer, several-name and film-composer "
            "soundtrack rules (Soundtrack credited to composers, Soundtrack credited to "
            "several names, Film soundtrack by one composer); a later artist album takes the "
            "song under the soundtrack-original rule (Soundtrack or compilation original). "
            + _STAMP
        ),
        when_to_change=(
            "Choose The album's own credit to file concept albums under their writers, or Not "
            "counted to keep each song with its singer's releases."
        ),
        safety=_SAFE,
    ),
    # Duets on two same-day albums, solo singles tagged as the band, uncontradicted precise
    # dates, library-copy fingerprints and library twins' album titles.
    "album_choice_same_day_duet_albums": SettingDetails(
        decides=(
            "A duet MusicBrainz shows on both singers' own albums released on one date, each "
            "crediting its own singer first, takes one singer's album with that singer as primary, "
            "or offers both albums for Review. The duet rule (Duet) gives a duet the credited "
            "primary artist's album, but the recordings' credits disagree on who is primary. By "
            "default the single's credit order decides. Only full dates count as the same day; the "
            "duet's earliest single credited to two or more names says who is first. " + _RESEARCH
        ),
        options=(
            choice(
                "single_credit",
                "The single's first credited artist · Recommended",
                "The album of the artist the duet's single credits first, with the duet credited "
                "in the single's order, marked the duet's albums came out the same day; the other "
                "singer's album ranks below it (the duet rule's partner album).",
            ),
            choice(
                "recording_credit",
                "The recording's first credited artist",
                "The recording's own first credited artist is the primary, whichever album that "
                "gives.",
            ),
            choice(
                "review",
                "Both albums, for Review",
                "Both singers' albums are offered as equals and the proposal waits for Review.",
            ),
        ),
        default=(
            "The single's first credited artist: the duet's single presents the pair, so its "
            "credit order says who is primary when the albums cannot."
        ),
        example=(
            '"When You Believe" is on Mariah Carey\'s "#1\'s" and Whitney Houston\'s "My Love Is '
            'Your Love", both released 1998-11-17. The single credits Mariah Carey first, so the '
            'song takes "#1\'s" with primary artist Mariah Carey ("Mariah Carey & Whitney '
            'Houston"), not "My Love Is Your Love".'
        ),
        interactions=(
            "The duet rule (Duet) must be primary_artist; albums on different days keep the "
            "duet rule's primary. The duet credit-order rule (Duet credit order) orders other "
            "credits by the release. " + _STAMP
        ),
        when_to_change=(
            "Choose The recording's first credited artist to keep MusicBrainz's recording credit, "
            "or Both albums, for Review to decide each such duet by hand."
        ),
        safety=_SAFE,
    ),
    "album_choice_solo_single_band_tag": SettingDetails(
        decides=(
            "When a file tagged as Emerson, Lake & Palmer holds Greg Lake's solo single, research "
            "can make the member its act, with the single as album, for Review, or keep the band "
            "in the tags. By default the soloist. Research looks for it when the file's "
            "fingerprint names the member's recording, or an opened recording of the song is "
            "credited to another single act whose own release came before the band's; one cached "
            "MusicBrainz artist lookup (member of band) proves the membership. It is the reverse "
            "of the band-credit rule (Band's release, singer in the file). " + _RESEARCH
        ),
        options=(
            choice(
                "soloist",
                "The soloist · Recommended",
                "The soloist is the file's act; the proposals of his recording are credited to him "
                "and marked solo single of a member of the band in the tags, for Review; the "
                "band's own later releases rank below them.",
            ),
            choice(
                "band_tag",
                "The band in the tags",
                "The band in the tags stays the file's act and the soloist's recording does not "
                "count.",
            ),
        ),
        default=(
            "The soloist: the original release is the member's solo single, so the soloist is the "
            "act that released the song."
        ),
        example=(
            'A file tagged Emerson, Lake & Palmer "I Believe in Father Christmas" (as on their '
            '1977 "Works Volume 2") is Greg Lake\'s 1975 solo single: research credits it to Greg '
            "Lake, album the single, for Review; MusicBrainz names him a member of the band."
        ),
        interactions=(
            "The band-credit rule (Band's release, singer in the file) credits a band whose "
            "singer the file names; a name/tags conflict (File name and tags name two acts) "
            "or a composer credit keeps its own identity. The Full Auto artist gate holds the "
            "re-credit for Review. " + _STAMP
        ),
        when_to_change=(
            "Choose The band in the tags when compilations deliberately credit the band for a "
            "member's solo recordings."
        ),
        safety=_SAFE,
    ),
    "album_choice_uncontradicted_precise_date": SettingDetails(
        decides=(
            "When MusicBrainz gives only the year or the year and month, another source of the act "
            "and album can supply a full date of that year, such as 1978-11-18 for Earth, Wind & "
            'Fire\'s "September". This refines the date-source order (Release date sources): by '
            "default the more precise date is kept when no source contradicts it; MusicBrainz "
            "still wins when the sources disagree. Contradicting means any date of that year that "
            "disagrees on a part both give, or a conflicting year. " + _RESEARCH
        ),
        options=(
            choice(
                "keep_precise",
                "Keep the more precise date · Recommended",
                "The fullest uncontradicted date of MusicBrainz's year is written, marked fuller "
                "release date from a source no other source contradicts.",
            ),
            choice(
                "first_source_precision",
                "The first source's precision",
                "The date keeps MusicBrainz's own precision (a year stays a year).",
            ),
        ),
        default=(
            "Keep the more precise date: a fuller date that no source contradicts adds detail "
            "without overriding MusicBrainz's year."
        ),
        example=(
            'Earth, Wind & Fire "September": MusicBrainz dates the single 1978, Wikipedia\'s data '
            "1978-11-18 and no source disagrees, so 1978-11-18 is written. Had a catalog given "
            "1978-12-01, the year 1978 would stay."
        ),
        interactions=(
            "The date-source order (Release date sources) decides a disagreement first; a "
            "disputed date still waits for Review. " + _STAMP
        ),
        when_to_change=(
            "Choose The first source's precision to write only what MusicBrainz itself dates."
        ),
        safety=_SAFE,
    ),
    "album_choice_library_fingerprint_identity": SettingDetails(
        decides=(
            "When a file's name and tags name different acts, a library copy that BeatNeat "
            "wrote or a reviewer verified, with the same stored fingerprint, can settle the act "
            "before the name/tags rule's length evidence. By default it does. Copies within ten "
            "seconds of the file's length whose title names the song are compared in memory (a bit "
            "error rate of at most 0.15 over about 30 seconds). " + _RESEARCH
        ),
        options=(
            choice(
                "accept",
                "Accept it as evidence · Recommended",
                "The act of the matching approved copy decides before the length evidence of the "
                "name/tags rule; the proposal is marked the file's fingerprint matches an approved "
                "library copy of this act, which Full Auto takes like the AcoustID fingerprint's "
                "confirmation.",
            ),
            choice(
                "ignore",
                "Ignore it",
                "Only an AcoustID match or the name/tags rule's length evidence decides; otherwise "
                "the proposal waits for Review.",
            ),
        ),
        default=(
            "Accept it as evidence: an approved copy with the same audio fingerprint is the same "
            "recording, so its act is the file's act."
        ),
        example=(
            "A file named George Jones - The Race Is On, tagged Jack Jones, 2:18 long (13 seconds "
            "from both acts' recordings): an approved library copy of Jack Jones's recording has "
            "the same fingerprint, so the file is Jack Jones's and Full Auto may write it."
        ),
        interactions=(
            "The name/tags rule (File name and tags name two acts) decides when no copy "
            "matches or copies of both acts match; an AcoustID match of the fingerprint comes "
            "first. " + _STAMP
        ),
        when_to_change=(
            "Choose Ignore it if approved copies in your library may carry wrong credits."
        ),
        safety=_SAFE,
    ),
    "album_choice_regional_twin_title": SettingDetails(
        decides=(
            'A file whose album tag is the European "Breakdance" can be retitled "Breakin\'", '
            "the US title under which its library twin, an approved copy of the same song by the "
            "same act, was written. By default only when other evidence confirms the same song, "
            "the twin's written recording being this one or the two fingerprints matching; the "
            "twin's title must be another edition's title of the album or its proposal of the same "
            "release group. It comes before the regional-title rule (Another region's "
            "title). " + _RESEARCH
        ),
        options=(
            choice(
                "confirmed_only",
                "Only when confirmed as the same song · Recommended",
                "The twin's title is taken only with the recording or fingerprint confirmation, "
                "marked album titled as the library twin of the same song is written; otherwise "
                "the regional-title rule keeps the file's own title.",
            ),
            choice(
                "twin_title",
                "Whenever the names agree",
                "The twin's title is taken whenever it is another edition's title of the album, "
                "without the confirmation.",
            ),
            choice(
                "never",
                "Never",
                "Library twins are not read; the regional-title and retitled-reissue rules "
                "(Another region's title, Retitled reissue) decide.",
            ),
        ),
        default=(
            "Only when confirmed as the same song: a similar name alone can belong to a different "
            "song, so the twin's title needs the recording or fingerprint proof."
        ),
        example=(
            'A file whose album tag is the European "Breakdance" while its library twin was '
            'written as the US "Breakin\'" takes "Breakin\'" only when the twin was written from '
            "the same MusicBrainz recording or the two fingerprints match; a different song with a "
            "similar title keeps its own."
        ),
        interactions=(
            "The regional-title rule (Another region's title) keeps a regional title when no "
            "twin decides; the retitled-reissue rule (Retitled reissue) chooses among the "
            "album's titles. " + _STAMP
        ),
        when_to_change=(
            "Choose Whenever the names agree to converge twins on their names alone, or Never to "
            "ignore twins."
        ),
        safety=_SAFE,
    ),
    "artist_name_preferred_spellings": SettingDetails(
        decides=(
            "The band's preferred spelling of its name, ahead of every other source of the "
            "artist-name authority (Plex's matched artist, MusicBrainz, the majority) except "
            'your own choice for the artist. By default "98°", not "98 Degrees". Each pair names a '
            "variant and the preferred spelling; every spelling of the variant (its identity: "
            'case, punctuation, a leading "The" aside) joins the preferred spelling\'s identity, '
            "whose canonical spelling is the preferred one. Library > Artist Names (artist "
            "names check, unification preview, unification confirmation) writes it "
            "library-wide as an automatic variant; approvals, Apply and Full Auto converge to "
            "it."
        ),
        options=(
            level("98 Degrees = 98° (default)", "The default pair: 98 Degrees is written 98°."),
            level(
                "Pairs",
                '"variant = preferred" pairs separated by semicolons or new lines ("=>" also '
                "works), 1-200 characters each side, each variant once, at most 64 pairs.",
            ),
            level("Empty", "No preferred spelling: the authority's own order decides."),
        ),
        default=(
            '98 Degrees = 98°: the band spells its own name "98°", not "98 Degrees", and an '
            "act's own spelling comes first."
        ),
        example=(
            'A library holds hundreds of files tagged "98 Degrees" and a few tagged "98°", and '
            'Plex\'s matched artist says "98 Degrees". With the default the audit plans "98 '
            'Degrees" -> "98°" for every file (class auto, kind preferred_spelling), the '
            "unification writes it, and a new approval writes 98°. Without the pair the two stay "
            "separate artists."
        ),
        interactions=(
            "Your own choice for the same artist (Tools > Artist names) comes before the "
            "preferred spelling; distinct MusicBrainz artists still keep two identities "
            "apart. Artist name spelling decides every artist without a pair. Bound into the "
            "Full Auto preview when changed; the audit's model is rebuilt when it changes."
        ),
        when_to_change=(
            "Add a pair for every act whose own spelling differs from what Plex or MusicBrainz "
            "show; empty it to let the authority decide."
        ),
        safety=(
            "The unification writes tags through the metadata transaction (preview, "
            "confirmation, verified backup, Undo, artist names unify undo) and journals every "
            "file; nothing changes until a reviewer confirms a plan."
        ),
    ),
}

__all__ = ["DETAILS"]
