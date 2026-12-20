"""Explanations of Settings > Naming: album-choice rules for unorderable releases, later main
editions, machine-renamed and "instrumental" file names, credited names, label showcases,
country editions, new mixes, approved library copies, album spelling and titles, title songs,
cast albums, edits and long versions.

Each rule is a selectable setting whose default is the library policy (research reads it through
``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md, "Every rule and its
setting", lists every rule with its code). The B-side rule
(``album_choice_b_side_before_soundtrack``) is explained in ``album_choice.py``.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_RESEARCH = (
    "Deep Research reads it when it ranks a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp "
    "(`deep-v12-ac<digest>-...`), so after a change the next processing pass researches every "
    "track whose research is not settled under the new value; the default keeps the stamp. A "
    "saved research run from before these rules is researched again only when one of these "
    "rules can change its answer; Deep Research on a path applies them to any track."
)
_WRITE = (
    "Apply, Full Auto and the desktop's Apply read it when they write an approval; a value other "
    "than the default is bound into the Full Auto preview, so its confirmation names it. Every "
    "interface reads the same saved setting."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)
_SAFE_WRITE = (
    "Nothing is written without an approval or a proven Full Auto route, its preview, a "
    "verified backup and the journal; a reviewer's own value (Approve with my values) is "
    "written as it stands. The rule never changes a title, an artist, a file name or a "
    "folder."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_unordered_single_hits_collection": SettingDetails(
        decides=(
            "When MusicBrainz dates a new song's single and the act's hits collection only to the "
            'same year or month, as for Kenny Rogers\' "Lady" (1980), research proposes the '
            "single, the collection or both for Review. The hits-collection debut rule (New song "
            "on a hits collection) gives a brand-new song first released on the act's hits "
            "collection that collection, and the single-before-hits-collection rule (Single before "
            "a hits collection) gives a single released shortly before the collection the single. "
            "An unorderable pair fits neither rule; this setting decides it, and by default the "
            "single counts as the song's original release. " + _RESEARCH
        ),
        options=(
            choice(
                "single",
                "The single · Recommended",
                "The act's single is the album, marked \"the single and the act's hits "
                'collection cannot be ordered by date; the single counts first". The '
                "collection is not proposed. The single-only rules decide Full Auto "
                "(automatic up to Single-only song, automatic until, else Review).",
            ),
            choice(
                "hits_collection",
                "The hits collection",
                "The hits-collection debut rule takes the collection, above the single, for "
                "Review, as for any brand-new song first released on the act's own hits "
                "collection.",
            ),
            choice(
                "review",
                "Both, for Review",
                'The single and the collection are both offered, each marked "the single and '
                "the act's hits collection cannot be ordered by date; Review decides\". Full Auto "
                "holds both.",
            ),
        ),
        default=(
            "The single: when the dates cannot order the two, the act's single is taken as the "
            "song's original release, as for Kenny Rogers' \"Lady\" and The Cars' \"Tonight She "
            'Comes".'
        ),
        example=(
            'Kenny Rogers "Lady" came out in 1980 as a Liberty single and on Kenny Rogers\' '
            "Greatest Hits; MusicBrainz dates both only to 1980. With The single the song takes "
            '"Lady" (1980); with The hits collection it takes "Kenny Rogers\' Greatest Hits" '
            "(1980) as the collection's brand-new song; with Both, for Review a reviewer chooses."
        ),
        interactions=(
            "The hits-collection debut rule (New song on a hits collection) and the "
            "single-before-hits-collection rule (Single before a hits collection) still "
            "decide every orderable pair. This rule only reads a pair those two cannot order, "
            "and only while the single-before-hits-collection rule takes the single. " + _STAMP
        ),
        when_to_change=(
            "Choose The hits collection to file such songs under the collection, as the "
            "hits-collection debut rule does, or Both, for Review to decide each such song by "
            "hand."
        ),
        safety=_SAFE,
    ),
    "album_choice_later_main_edition_date": SettingDetails(
        decides=(
            "A song found only on a regional or later-year issue of an album within two years, not "
            "a deluxe or reissue, takes either the album's first title and date or that issue's. "
            "The issue must be the album itself under its own title, not a deluxe, special, "
            "anniversary or bonus edition, and one later than those two years counts as a reissue. "
            "The edition-only rule (Song only on an edition) takes the edition that added a song "
            "as its album, with that edition's own title and date when it came in a later year. By "
            "default a main edition keeps the original album's title and date. " + _RESEARCH
        ),
        options=(
            choice(
                "original_album_date",
                "The original album's date · Recommended",
                "The proposal keeps the album's own title and its first release date, the "
                "edition's release id kept (its tracklist gives the song's position), marked "
                "\"song added on a later main edition of the album; the album's original date "
                'is kept". An edition titled as a deluxe, special or anniversary edition, or '
                "with such a disambiguation, still takes its own title and date.",
            ),
            choice(
                "edition_date",
                "That edition's date",
                "The edition-only rule's answer stands: the later edition's own title and date.",
            ),
        ),
        default=(
            "The original album's date: a later main edition is the same album, so every song "
            "of it keeps one album title and one date in Plex, as for *NSYNC's US edition."
        ),
        example=(
            '"(God Must Have Spent) A Little More Time on You" is not on the 1997-05-30 German '
            "edition of *NSYNC; the 1998-03-24 US edition added it. With The original album's "
            'date the song takes "*NSYNC" (1997-05-30), as its approved library twins do; with '
            'That edition\'s date it takes "*NSYNC" (1998-03-24), two dates under one album.'
        ),
        interactions=(
            "The edition-only rule (Song only on an edition) decides whether the edition is "
            "taken at all (its mark waits for Review); this rule only dates a main edition. "
            + _STAMP
        ),
        when_to_change=(
            "Choose That edition's date for a library that dates each regional edition by its "
            "own release."
        ),
        safety=_SAFE,
    ),
    "album_choice_machine_renamed_file_name": SettingDetails(
        decides=(
            "Which identity research follows when a file's name repeats an outside fingerprint "
            "match of another song (a tool renamed it after an AcoustID match) while its tags "
            "and its folder name the hit. Research normally lets an explicit Artist - Title file "
            "name decide; the AcoustID match agreeing with it looks like proof, but the name "
            "came from that match. The rule applies when the file name names another song or "
            "act than the tags, one of the file's AcoustID matches (at most two recordings read, "
            "cached) is the file name's song and not the tags', and a folder names the tags' "
            "song, act or album, or is a chart folder (Billboard, Hot 100, Top 40, Hits ...) of "
            "the tags' year. An approved library copy whose fingerprint matches the file and "
            "whose title is the file name's keeps the file name. By default the tags and the "
            "folder decide. " + _RESEARCH
        ),
        options=(
            choice(
                "tags_and_folder",
                "The tags and the folder · Recommended",
                "Research searches the tags' song and treats a name built from the tags as the "
                "file's identity (the file is never renamed). Every proposal is marked \"file "
                "name repeats a fingerprint match of another song; the tags and folder name the "
                'song", which Full Auto holds on every route until Review confirms it.',
            ),
            choice(
                "file_name",
                "The file name",
                "The file name and the AcoustID match decide, as for any explicit Artist - Title "
                "file name.",
            ),
        ),
        default=(
            "The tags and the folder: a file name a tool built from a fingerprint match is no "
            "independent evidence, while the tags and the folder still agree on the hit, as for "
            "machine-renamed files in chart folders."
        ),
        example=(
            'In a "Billboard Hot 100 2006" folder, "Taylor Hicks - The Distance.mp3" is tagged '
            'Taylor Hicks "Do I Make You Proud" (2006); its AcoustID match names The Distance '
            "(2009), the name the renaming tool gave it. With The tags and the folder research "
            'proposes "Do I Make You Proud", for Review; with The file name it proposes The '
            "Distance."
        ),
        interactions=(
            "The name-and-tags rule (File name and tags name two acts) decides a name/tags "
            "conflict without a fingerprint match; the library-copy fingerprint rule (Library "
            "copy's fingerprint as identity) lets an approved copy's fingerprint decide; the "
            "fingerprint-identity setting (Fingerprint against the file name) decides when "
            "the fingerprint agrees with the tags. " + _STAMP
        ),
        when_to_change=(
            "Choose The file name for a library whose file names are hand-made and more reliable "
            "than its tags."
        ),
        safety=_SAFE,
    ),
    "album_choice_instrumental_file_name": SettingDetails(
        decides=(
            'What happens when a file\'s name says "instrumental", "a cappella" or "acapella" '
            "while its tags name the vocal song (the title carries no such word) and research's "
            "proposal is the vocal song: the instrumental and the vocal take usually share the "
            "length, and without a fingerprint nothing tells them apart. By default the track "
            "is held for a listen. " + _RESEARCH
        ),
        options=(
            choice(
                "hold_for_listen",
                "Hold for a listen · Recommended",
                'Every proposal of the vocal song is marked "file name names an instrumental or '
                "a cappella version the tags do not; hold for a listen\", with the file name's "
                "word as evidence. Full Auto holds the whole track (`instrumental_file_name`); a "
                "reviewer listens and approves either version.",
            ),
            choice(
                "tags",
                "Follow the tags",
                "The tags' vocal song is proposed without the mark.",
            ),
        ),
        default=(
            "Hold for a listen: the two versions usually share the length, so only a listener "
            "can tell which one the file holds, and a wrong guess writes the vocal song's tags "
            "on an instrumental."
        ),
        example=(
            '"Ne-Yo - Because Of You (Instrumental).mp3" is tagged with the vocal song from a '
            "Promo Only radio disc; the vocal album take and the single's instrumental are both "
            "3:45. With Hold for a listen it waits for Review whatever research found; with "
            "Follow the tags the vocal single can be written."
        ),
        interactions=(
            "The other-performance check (Another act or version) still holds a proposal "
            "whose own title names another performance than the file. " + _STAMP
        ),
        when_to_change=(
            "Choose Follow the tags for a library whose file names carry stale words the tags "
            "corrected."
        ),
        safety=_SAFE,
    ),
    "album_choice_credited_name": SettingDetails(
        decides=(
            "When MusicBrainz credits a recording to a pseudonym or a name sharing no word with "
            "the artist's, the artist an approval writes is that credit or the performer, as Bill "
            "Parsons or Bobby Bare. Research proposes the release's credit; at write time an "
            "approval can turn it into the performer's name when the Library knows that name as a "
            "MusicBrainz alias (the alias step of Approved credit spelling). By default the "
            "credited name is written. Research reads it, and so do Apply, Full Auto and the "
            "desktop's Apply when they converge a credit to the Library's spelling. " + _RESEARCH
        ),
        options=(
            choice(
                "credited_name",
                "The credited name · Recommended",
                'The credit stays, marked "credited under the name the release uses, not the '
                "performer's own name\". At write time a MusicBrainz alias is a Library spelling "
                'only when it shares a word with the credit ("Pras" and "Pras Michel"), never '
                'another name ("Bill Parsons" stays).',
            ),
            choice(
                "performer",
                "The performer's own name",
                "Research writes the artist's own MusicBrainz name in place of the credited one "
                "(marked \"credited to the performer's own name, not the name the release "
                'uses"), and an alias of another name may converge at write time.',
            ),
        ),
        default=(
            "The credited name: the file carries the name the release, the label and Plex show "
            'for the recording, as for "The All American Boy".'
        ),
        example=(
            '"The All American Boy" (1958, Fraternity) is Bobby Bare\'s recording credited to '
            "Bill Parsons. With The credited name the single is written as Bill Parsons, as "
            "the label and Plex show it; with The performer's own name it is written as Bobby "
            "Bare."
        ),
        interactions=(
            "Approved credit spelling converges the credit to the Library's spelling; this "
            "rule keeps its alias step to spellings of the same name. The preferred-spelling "
            "rule (Band's preferred spellings) still wins for a listed variant. " + _STAMP
        ),
        when_to_change=(
            "Choose The performer's own name for a library filed by performers whatever the "
            "label credited."
        ),
        safety=_SAFE,
    ),
    "album_choice_showcase_group_album": SettingDetails(
        decides=(
            'A release titled "<label or artist> Presents <group>" that MusicBrainz types '
            "Compilation can be proposed for the group's songs as its album, with the group as "
            'album artist, as QB Finest for "Oochie Wally". Otherwise it is a Various Artists '
            "compilation, or the act's own compilation that no album rule takes. The group the "
            "title presents must be the song's act (a possessive \"'s\" aside); MusicBrainz may "
            "credit such an album to Various Artists, the presenter or the group. By default it "
            "is the group's album. " + _RESEARCH
        ),
        options=(
            choice(
                "group_album",
                "The group's album · Recommended",
                "The showcase ranks as the group's album, marked \"label showcase album credited "
                "to a group name counts as the group's album\"; the usual chronology decides it "
                "against the group's singles and later albums.",
            ),
            choice(
                "various_artists",
                "Various Artists",
                "The showcase is a compilation (a Various Artists original, or the hits-collection "
                "debut rule's collection), never the group's album.",
            ),
        ),
        default=(
            "The group's album: the showcase presents the group's own recordings under the "
            "group's name, so it is filed as the group's album, as for QB Finest's \"Oochie "
            'Wally".'
        ),
        example=(
            '"Oochie Wally" first came out on "Nas & Ill Will Records Presents QB\'s Finest" '
            "(2000-12), then as a single. With The group's album the song takes the showcase, "
            "album artist QB Finest; with Various Artists it takes the single or Bravehearts' "
            "later album."
        ),
        interactions=(
            "The artist-credited compilation rule (Compilation credited to an artist) still "
            "decides a label compilation credited to one artist for his own songs; the "
            "album-before-single rule (Album before the single) may take a showcase that came "
            "before the single too. " + _STAMP
        ),
        when_to_change=(
            "Choose Various Artists to keep label showcases under Various Artists in Plex."
        ),
        safety=_SAFE,
    ),
    "album_choice_debut_edition_country": SettingDetails(
        decides=(
            "Which of the act's albums carrying the song is its album when the act released "
            "albums of two countries in the same year (a British act's UK LP and its US label's "
            "differently titled LP). Without this rule research takes the earliest date; by "
            "default the edition of the act's original country leads. The act's country comes "
            "from its MusicBrainz artist lookup (one cached read, the band-membership lookup's); "
            "each album's country from its earliest edition among the opened recordings. "
            + _RESEARCH
        ),
        options=(
            choice(
                "original_country",
                "The act's original country · Recommended",
                "The album of the act's country leads, marked \"the album of the act's original "
                "country leads its other country's album of that year\"; without the act's "
                "country, or without an album of that country, research's order stands.",
            ),
            choice(
                "earliest_date",
                "The earliest date",
                "The earliest dated album leads, whatever its country.",
            ),
            choice(
                "review",
                "Both, for Review",
                "Both albums are marked \"the act's albums of two countries cannot be ordered by "
                'date; Review decides". Full Auto holds them.',
            ),
        ),
        default=(
            "The act's original country: the home country's album is the act's own release, "
            "and a same-year album of another country is its regional counterpart, as for "
            "Herman's Hermits."
        ),
        example=(
            '"Mrs. Brown, You\'ve Got a Lovely Daughter" is on the US "Introducing Herman\'s '
            'Hermits" (1965-02) and the UK "Herman\'s Hermits" (1965-09). With The act\'s '
            'original country the song takes "Herman\'s Hermits", as its approved copies do; '
            'with The earliest date it takes "Introducing Herman\'s Hermits".'
        ),
        interactions=(
            "The cover-country rule (Cover country) chooses the original country's cover; "
            "this rule chooses the album. The regional-title rule (Another region's title) "
            "and the retitled-reissue rule (Retitled reissue) decide titles within one "
            "album's editions. " + _STAMP
        ),
        when_to_change=(
            "Choose The earliest date for a library filed by first release whatever the "
            "country, or Both, for Review to decide each case."
        ),
        safety=_SAFE,
    ),
    "album_choice_new_mix_rerelease": SettingDetails(
        decides=(
            "The date of a mix first released on a re-release of a single: MusicBrainz files the "
            "re-release in the single's release group, so the proposal would carry the group's "
            "first release date, years before the mix existed. The rule applies to a single "
            "whose recording is a mix (its title or disambiguation, or the file's title, names a "
            "mix) when every release of the group carrying that recording came after the "
            "group's first release. By default the mix keeps its own date. " + _RESEARCH
        ),
        options=(
            choice(
                "own_date",
                "Its own date · Recommended",
                'The proposal is dated by the re-release that introduced the mix, marked "a '
                're-release single introduced this mix; dated by that re-release".',
            ),
            choice(
                "original_date",
                "The original single's date",
                "The single group's first release date, so the mix and the original single "
                "share one album and date in Plex.",
            ),
        ),
        default=(
            "Its own date: the mix did not exist before the re-release, so the re-release is "
            'the mix\'s first release, as for "Magic Carpet Ride".'
        ),
        example=(
            'Mighty Dub Katz "Magic Carpet Ride" came out in 1995; the Fatboy Slim Latin Ska '
            "Acid Breakbeat mix first came out on the 1997 UK re-release. With Its own date the "
            'mix takes "Magic Carpet Ride" (1997); with The original single\'s date it takes '
            "1995-06-27."
        ),
        interactions=(
            "The hits-collection remix rule (Remix on a hits collection) decides a remix "
            "first released on the act's hits collection; the longer-take rule (Longer take) "
            "a longer take. " + _STAMP
        ),
        when_to_change=(
            "Choose The original single's date to keep a single's mixes together under one date."
        ),
        safety=_SAFE,
    ),
    "album_choice_va_library_copy_evidence": SettingDetails(
        decides=(
            "Whether an approved library copy sitting on a Various Artists compilation (not a "
            "soundtrack) is evidence of the song's original release. A track can be kept as a "
            "VA original only because an approved copy sits there. By default that is not "
            "enough: research moves it to the artist's original and flags the approved copy "
            "for reopening (that approval was probably an error). Deep Research reads it when "
            "the approved copies' fingerprint check (Unresolved rows against library copies) "
            "finds such a copy. " + _RESEARCH
        ),
        options=(
            choice(
                "research_artist_original",
                "Research the artist's original · Recommended",
                "The copy confirms the song's identity but settles no album; research's "
                "answer stands (the artist's album or single when it knows one). The "
                'proposals are marked "an approved library copy on a Various Artists '
                'compilation proves no original; reopen it", with evidence naming the copy, '
                "which Finding contradicting approvals lists with reason reopen.",
            ),
            choice(
                "keep_with_copy",
                "Keep the copy's compilation",
                "The copy settles like any approved copy: research's proposal of the same "
                "compilation, when it leads, is marked settled by the copy.",
            ),
        ),
        default=(
            "Research the artist's original: a compilation gathers songs first released "
            "elsewhere, so an approved copy there proves who the song is, not its original "
            'album, as for Devon\'e "Energy".'
        ),
        example=(
            'Devon\'e "Energy" was kept on the 1996 compilation 100% Pure Dance because its '
            "approved twin sat there. With Research the artist's original research proposes "
            "Devon'e's own release and the twin is listed for reopening; with Keep the copy's "
            "compilation the compilation stands."
        ),
        interactions=(
            "The fingerprint check (Unresolved rows against library copies) and the "
            "library-copy fingerprint rule (Library copy's fingerprint as identity) find the "
            "copy; the approved-copy contradictions audit (Approved copies a later decision "
            "contradicts) lists it. " + _STAMP
        ),
        when_to_change=(
            "Choose Keep the copy's compilation when the approved compilation copies were "
            "decided on purpose."
        ),
        safety=_SAFE,
    ),
    "album_choice_unordered_single_compilation": SettingDetails(
        decides=(
            "The album of a song the act released on its own single (often a B-side) and on a "
            "multi-artist Various Artists compilation (not a soundtrack) when MusicBrainz's "
            "dates cannot order them. The unordered single-and-soundtrack rule (Single and "
            "soundtrack the day cannot order) gives an unorderable single and soundtrack the "
            "soundtrack; it does not extend to compilations, and by default the single counts "
            "first. " + _RESEARCH
        ),
        options=(
            choice(
                "single",
                "The single · Recommended",
                "The act's single counts first (for a single titled for another song, the B-side "
                'rule names it), marked "the single and a Various Artists compilation cannot be '
                'ordered by date; the single counts first".',
            ),
            choice(
                "compilation",
                "The compilation",
                "The compilation stays the song's VA original unless the single provably came "
                "first.",
            ),
            choice(
                "review",
                "Both, for Review",
                'The single and the compilation are both offered, marked "the single and a '
                'Various Artists compilation cannot be ordered by date; Review decides".',
            ),
        ),
        default=(
            "The single: a multi-artist compilation gathers songs released elsewhere, so the "
            "act's own single is the song's original release, as for \"Santa Baby\"."
        ),
        example=(
            'The Pussycat Dolls\' "Santa Baby" is a B-side of the Stickwitu single (2005) and on '
            "the compilation Sweet Tracks 2005, dated only 2005. With The single it takes "
            '"Stickwitu", album artist The Pussycat Dolls; with The compilation it takes Sweet '
            "Tracks 2005 under Various Artists."
        ),
        interactions=(
            "The unordered single-and-soundtrack rule (Single and soundtrack the day cannot "
            "order) still decides soundtracks; the B-side rule (B-side before a soundtrack) "
            "names the single that counts. " + _STAMP
        ),
        when_to_change=(
            "Choose The compilation to keep such songs on the compilation, or Both, for Review "
            "to decide each song."
        ),
        safety=_SAFE,
    ),
    "album_choice_debut_singles_collection": SettingDetails(
        decides=(
            "When an act's debut LP gathers its earlier singles, MusicBrainz types it a "
            "compilation, and the songs either take that LP as their album, for Review, or stay on "
            "their singles. The rule extends the best-of debut rule (Debut LP titled as a best-of, "
            'a debut titled "The Best of ..." with new tracks) to debut LPs of collected sides. It '
            "applies only to an LP of the pre-LP era (to 1966), the earliest album of the act "
            "among the opened recordings (collections included), that collects the song's own "
            "single at most Much later album before it. By default such an LP is the act's "
            "album. " + _RESEARCH
        ),
        options=(
            choice(
                "artist_album",
                "The act's album · Recommended",
                "The debut LP ranks as the act's album, marked \"the act's debut LP collects its "
                'earlier singles and is its album", which waits for Review; the hits-collection '
                "detection leaves it alone.",
            ),
            choice(
                "collection",
                "A collection",
                "The LP is a collection; its singles stay singles.",
            ),
        ),
        default=(
            "The act's album: in the pre-LP era an act's first LP often gathered its singles and "
            "is still its first album, as for Kitty Wells' Country Hit Parade and LaVern Baker."
        ),
        example=(
            "Kitty Wells' Country Hit Parade (1956) was her first LP, gathering Decca singles "
            'such as "Makin\' Believe" (1955). With The act\'s album the single takes "Kitty '
            "Wells' Country Hit Parade\" (1956), for Review; with A collection it stays the 1955 "
            "single."
        ),
        interactions=(
            "The best-of debut rule (Debut LP titled as a best-of) decides a best-of debut of "
            "new tracks first; the hits-collection album rule (Album that collects hits) "
            "still decides every later collection. " + _STAMP
        ),
        when_to_change=(
            "Choose A collection for a library that files collected singles under the singles."
        ),
        safety=_SAFE,
    ),
    "album_choice_album_before_single": SettingDetails(
        decides=(
            "The album of a song the act's album carried before the act's single of it, when "
            "MusicBrainz types that album as a compilation under a plain title (an LP of new "
            "tracks): the album was the recording's first release. Without this rule research "
            "takes the single, or the collection of the hits-collection debut rule (New song "
            "on a hits collection); by default it takes the album. A collection title "
            '("Greatest Hits") stays with the hits-collection debut rule. ' + _RESEARCH
        ),
        options=(
            choice(
                "album",
                "The album · Recommended",
                "The album ranks as the act's album, marked \"the act's album came out before "
                "its single; the album is the song's first release\".",
            ),
            choice(
                "single",
                "The single",
                "The album does not count; the act's single is the song's album (neither the "
                "act's album nor the hits-collection debut rule's collection).",
            ),
            choice(
                "review",
                "Both, for Review",
                "The album leads, marked \"the act's album came out before its single; Review "
                'decides", and Full Auto holds it.',
            ),
        ),
        default=(
            "The album: it came out before the single, so it is the recording's first release "
            'whatever its MusicBrainz type, as for James Brown\'s "Night Train".'
        ),
        example=(
            'James Brown\'s King LP "Night Train" (1961, twelve instrumentals, typed '
            "compilation) came out a year before the 1962 single. With The album the song takes "
            '"Night Train" (1961); with The single it takes the 1962 single.'
        ),
        interactions=(
            "The hits-collection debut rule (New song on a hits collection) decides a "
            "collection titled as one; a separate guard still marks an album dated 4 to 12 "
            "years before the act's single as mis-dated. " + _STAMP
        ),
        when_to_change=(
            "Choose The single to keep singles ahead of compilation-typed LPs, or Both, for Review."
        ),
        safety=_SAFE,
    ),
    "album_choice_reissue_only_catalog_date": SettingDetails(
        decides=(
            "The year written for an album MusicBrainz knows only from a later CD reissue "
            "(its first date in the CD era, 1983 or later) while the file's own tags of the "
            "same album, or a catalog's statement of the same album, give an LP-era year at "
            "least ten years earlier. The date-source rule (Release date sources) lets "
            "MusicBrainz win a date disagreement; a missing first issue is no disagreement. "
            "By default the original LP year is kept. " + _RESEARCH
        ),
        options=(
            choice(
                "original_lp_year",
                "The original LP's year · Recommended",
                "The LP's year is written (the year alone: its day is unproven), marked \"only a "
                'later CD reissue is catalogued; the original LP year is kept".',
            ),
            choice(
                "catalog_date",
                "The catalog's date",
                "MusicBrainz's CD date is written.",
            ),
        ),
        default=(
            "The original LP's year: the CD is a reissue, so its date is not the album's first "
            "release, as for Christmas With Marty Robbins."
        ),
        example=(
            "Christmas With Marty Robbins was a 1967 Columbia LP; MusicBrainz lists only a 2001 "
            "CD with the same eleven tracks. A file tagged 1967 keeps 1967 with The original "
            "LP's year; with The catalog's date it would be written 2001."
        ),
        interactions=(
            "The date-source rule (Release date sources) still orders disagreeing dates of "
            "one release; the precise-date rule (Fuller date no source contradicts) keeps a "
            "fuller date of the same year. " + _STAMP
        ),
        when_to_change=(
            "Choose The catalog's date when the files' years are unreliable and MusicBrainz's "
            "reissue dates are preferred."
        ),
        safety=_SAFE,
    ),
    "album_artist_accompaniment_credit": SettingDetails(
        decides=(
            'Each written approval either keeps a credit such as "Neil Sedaka with Stan '
            'Applebaum and His Orchestra" in the album artist or writes the plain name, since '
            'Plex splits an act\'s albums when copies differ. A "with ...", "accompanied by '
            '..." or "conducted by ..." credit naming an orchestra, chorus, singers, strings, '
            "band or the like is always accompaniment; a credit of the act's own ensemble "
            '("Count Basie and His Orchestra") only when the Library already knows the plain '
            "name. By default the album artist is the plain name. " + _WRITE
        ),
        options=(
            choice(
                "plain_name",
                "The plain Plex name · Recommended",
                "The album artist is the act's plain name, then the Library's spelling of it; "
                "the track artist follows the featured-artist settings.",
            ),
            choice(
                "as_credited",
                "The release's credit",
                "The album artist is written as research, a twin or the written artist "
                'credits it (a featured or "with" guest is still dropped by Featured artist '
                "as album artist).",
            ),
        ),
        default=(
            "The plain Plex name: copies written with and without the accompaniment credit "
            "would split the act's albums in Plex, as for Neil Sedaka's \"Stairway to Heaven\"."
        ),
        example=(
            'One copy of Neil Sedaka\'s 1960 single "Stairway to Heaven" was written with album '
            "artist Neil Sedaka with Stan Applebaum and His Orchestra (the single's credit), "
            "another with Neil Sedaka: two albums in Plex. With The plain Plex name both are "
            "written as Neil Sedaka."
        ),
        interactions=(
            "Album artist featured credit (Featured artist as album artist) drops featured "
            'and "with" guests; approved credit spelling and approved album spelling converge '
            "the result to the Library's spelling."
        ),
        when_to_change=(
            "Choose The release's credit for a library that keeps orchestra credits in album "
            "artists."
        ),
        safety=_SAFE_WRITE,
    ),
    "approved_copy_contradictions": SettingDetails(
        decides=(
            "Whether the approved library copies that contradict a later decision for the "
            "same recording are rewritten. Finding contradicting approvals (read-only) finds "
            "approved copies (an applied proposal BeatNeat wrote, or tags a reviewer kept "
            "as Verified correct as is) whose album, edition (the date's year) or "
            "album-artist spelling differs from the copy of the same recording decided last "
            "(the same song by the same act sharing the MusicBrainz recording id or a "
            "matching stored fingerprint), each with the proposed rewrite; rewrite preview "
            "binds the rewrites and rewrite confirmation writes them. By default they are "
            "rewritten in a follow-up batch."
        ),
        options=(
            choice(
                "rewrite_follow_up",
                "Rewrite them in a follow-up · Recommended",
                "The confirmed rewrite records each copy's album, album artist and date as a "
                "reviewer approval of values (Approve with my values, an evidence note naming "
                "the deciding copy) and writes it through Apply (backup, staged copy, "
                "verification, journal), the title, artist, file name and folder kept.",
            ),
            choice(
                "report_only",
                "List them only",
                "The audit and the preview list the contradictions; the execute refuses.",
            ),
        ),
        default=(
            "Rewrite them in a follow-up: an approved copy that disagrees with the later "
            "decision splits one recording between two albums or dates, and the follow-up batch "
            "brings it in line through the normal Apply path."
        ),
        example=(
            'A later decision puts Bon Jovi\'s "Always" on its original album while an approved '
            "copy sits under the hits collection Cross Road; the audit lists that copy with the "
            "album, album artist and date of the later decision, and the confirmed execute "
            "rewrites it."
        ),
        interactions=(
            "The VA-copy evidence rule (Approved copy on a VA compilation) flags copies for "
            "reopening, which the audit lists; the fingerprint check (Unresolved rows against "
            "library copies) and the library-copy fingerprint rule (Library copy's "
            "fingerprint as identity) use the same approved copies."
        ),
        when_to_change=(
            "Choose List them only to review the contradictions without any write from this "
            "operation."
        ),
        safety=(
            "The audit and the preview never write. The execute writes only the confirmed "
            "copies, each through the normal Apply path with a verified backup and the journal "
            "(Undo per file); a changed file refuses the whole confirmation, a refused write is "
            "skipped and reported."
        ),
    ),
    "album_choice_library_fingerprint_holds": SettingDetails(
        decides=(
            "Whether Deep Research compares a file whose identity or version is unresolved with "
            "the approved library copies' stored fingerprints (the tool's own Chromaprint "
            "comparison, a bit error rate of at most 0.15), the check a reviewer otherwise does "
            "by hand. Unresolved: research proposed nothing, its leading proposal carries an "
            "identity or version mark (the fingerprint names another recording, another act's "
            'or version\'s recording, a name/tags conflict, a machine-renamed or "instrumental" '
            "file name, a tagger's identity the names contradict), or no AcoustID match names "
            "the leading recording. Copies are found by the tags', the file name's and "
            "research's titles within ten seconds of the file's length. Full Auto reports a "
            "held row's matches (`library_fingerprint_check`). " + _RESEARCH
        ),
        options=(
            choice(
                "settle",
                "Settle what the copies prove · Recommended",
                "While the library-copy fingerprint rule (Library copy's fingerprint as "
                "identity) accepts library fingerprints: copies of one song and album that "
                "research's leading proposal names settle it (the mark \"the file's "
                'fingerprint matches an approved library copy of this act", which Full Auto '
                "counts as the fingerprint's confirmation, and \"identity and album settled by "
                "an approved library copy's matching fingerprint\"); copies that disagree hold "
                "every proposal for Review; a copy's album research does not propose only "
                "confirms the identity; with no proposal at all the copy's values are "
                "proposed for Review. Never: a copy's album moving another proposal up, a VA "
                "soundtrack credited to a track artist, an LP titled after two songs as a "
                "single.",
            ),
            choice(
                "report",
                "Report the matches only",
                "The matching copies are added as evidence with a run note; nothing is marked "
                "or settled.",
            ),
            choice(
                "off",
                "Do not compare",
                "No comparison runs (the library-copy fingerprint rule still decides a name/tags "
                "conflict).",
            ),
        ),
        default=(
            "Settle what the copies prove: an approved copy with the file's fingerprint is the "
            "same recording, so the comparison settles holds a reviewer would otherwise settle "
            "by hand, under the library-copy fingerprint rule."
        ),
        example=(
            "A held file is researched to an album its approved twin also carries, and no "
            "AcoustID match names the leading recording. With Settle what the copies prove it "
            "leads with the twin's fingerprint as identity evidence and can be written; a twin "
            "on another album only confirms who the song is. With Report the matches only the "
            "twin is listed as evidence and the hold stays."
        ),
        interactions=(
            "The library-copy fingerprint rule (Library copy's fingerprint as identity) must "
            "accept library fingerprints for settling; the VA-copy evidence rule (Approved "
            "copy on a VA compilation) decides copies on Various Artists compilations. " + _STAMP
        ),
        when_to_change=(
            "Choose Report the matches only to see the matches without any change, or Do not "
            "compare to skip the extra database read."
        ),
        safety=_SAFE,
    ),
    "album_choice_track_position_edition": SettingDetails(
        decides=(
            "For a proposal dated as the album's original release but found on a later reissue, "
            "Ladies' Night for instance, the written position is 1/6 from the 1979 LP or 10/12 "
            "from the 2013 GB reissue. The proposed edition's position would write a reissue's "
            "numbers. The earliest dated edition of the original year that lists the song gives "
            "it, else the earliest edition that does. " + _RESEARCH
        ),
        options=(
            choice(
                "original_edition",
                "The original edition · Recommended",
                "The original edition's position, marked \"track position from the original "
                "edition's tracklist\" when it differs.",
            ),
            choice(
                "proposed_release",
                "The proposed release",
                "The proposed edition's position.",
            ),
        ),
        default=(
            "The original edition: the file is dated as the original album, so its track and "
            "disc numbers come from that album's tracklist, not a reissue's."
        ),
        example=(
            "Ladies' Night (1979) was proposed on the 2013 GB reissue, track 10 of 12; the "
            "original LP has it as 1 of 6. With The original edition 1/6 is written; with The "
            "proposed release 10/12. Sex Packets: 1/14, not the 2026 reissue's 19/19."
        ),
        interactions=(
            "Album change track numbers (Track numbers on album change) decides whether a "
            "position is written at all. " + _STAMP
        ),
        when_to_change=(
            "Choose The proposed release for a library that tags files by the edition they "
            "came from."
        ),
        safety=_SAFE,
    ),
    "approved_album_spelling": SettingDetails(
        decides=(
            "The spelling an approved album title and album artist are written in. Plex files "
            "an album by its exact title and album-artist strings, so copies of one album "
            "written in two spellings split it (Joan Jett and Joan Jett & The Blackhearts, "
            "Martha and the Vandellas and Martha Reeves and the Vandellas, a ratio colon or a "
            "curly apostrophe in the title). The copies of the same release group BeatNeat "
            "wrote, else the Library's copies of the same album title key with a related album "
            "artist, decide by majority; a tie, a look-alike stand-in or a change between "
            "Various Artists and an act never converges. The approval records the album title in "
            "that spelling, so Apply writes exactly the approved values; the album artist, "
            "which an approval does not record, converges when Apply writes the file. " + _WRITE
        ),
        options=(
            choice(
                "library_majority",
                "The Library's majority · Recommended",
                "The album title and album artist most of the Library's copies of that album "
                "use, the written file left out of the count.",
            ),
            choice(
                "as_researched",
                "As researched",
                "The approval's own spelling.",
            ),
        ),
        default=(
            "The Library's majority: Plex splits an album written in two spellings, so a new "
            "copy follows the spelling most of the album's copies already use."
        ),
        example=(
            "The Velvet Rope: seven copies say album artist Janet Jackson, five say Janet. A new "
            "approval researched as Janet is written as Janet Jackson with The Library's "
            "majority; with As researched it would add a sixth Janet copy."
        ),
        interactions=(
            "Approved credit spelling converges the artist and album artist to the act's "
            "spelling first; the accompaniment-credit rule (Orchestra in the album artist) "
            "drops orchestra credits."
        ),
        when_to_change=(
            "Choose As researched to write each approval's own spelling and unify albums later "
            "by hand."
        ),
        safety=_SAFE_WRITE,
    ),
    "album_title_source": SettingDetails(
        decides=(
            "Where a proposal's album title comes from. MusicBrainz groups a release's "
            "editions in a release group and names the group after one of them, which can be "
            "another edition's title, a later retitling or a shortening; the release research "
            "decided on carries its own title. Deep Research and Identification read it for "
            'every release they propose; a trailing bracketed edition qualifier ("(Super '
            'Deluxe Edition)", "(2011 Remaster)", "[Bonus Tracks]") is no part of the title, '
            'a version ("(Acoustic Version)", "(Live)") is. The retitled-reissue rule '
            "(Retitled reissue), the regional-title rule (Another region's title) and the "
            "library-twin title rule (Library twin's album title) still choose another "
            "edition's or the library twin's title afterwards. " + _RESEARCH
        ),
        options=(
            choice(
                "release_title",
                "The release's own title · Recommended",
                "The decided release's title, its edition qualifier removed; the release "
                "group's title only when the release has none.",
            ),
            choice(
                "release_group_title",
                "The release group's title",
                "The release group's title (a reissue suffix the release lacks is not added).",
            ),
        ),
        default=(
            "The release's own title: a release group can carry a title the album itself never "
            "had, while the decided release carries the title printed on it."
        ),
        example=(
            'Phil Seymour\'s 1981 LP "Phil Seymour" sits in a release group titled "Phil '
            'Seymour 1"; Steam\'s 1969 LP "Steam" in one titled "Na Na Hey Hey Kiss Him '
            'Goodbye"; Queens of the Stone Age\'s "Rated R" in one titled "R". With The '
            'release\'s own title they are written "Phil Seymour", "Steam" and "Rated R"; '
            "with The release group's title as the groups name them."
        ),
        interactions=(
            "Retitled reissue, regional title (Another region's title) and library twin's "
            "title (Library twin's album title) start from this title. " + _STAMP
        ),
        when_to_change=(
            "Choose The release group's title to name albums as MusicBrainz groups them."
        ),
        safety=_SAFE,
    ),
    "album_choice_tag_year_original": SettingDetails(
        decides=(
            "When a file's tag year or chart folder dates the original, research's lead, if an "
            "acoustic, live or other re-recording or a reissue dated over a year later, can give "
            "way to an earlier proposal. Other re-recordings are a cappella, re-recorded and "
            "alternate versions, and a reissue counts only when another proposal has its album "
            "from the tag or folder year. The earliest proposal of the same act that is no "
            "re-recording, is dated at most a year after the tag year and that the fingerprint "
            "does not refute leads, marked, and is first in Review; research keeps its order when "
            "no such proposal exists. A later album of the act the album-choice rules chose (a "
            "duet's, a single's) is never displaced, and a file whose own title names a version "
            '("(Acoustic)") is left alone. ' + _RESEARCH
        ),
        options=(
            choice(
                "original_first",
                "The original first · Recommended",
                "The original recording the tag year or chart folder dates leads; the "
                "re-recordings and later releases follow it.",
            ),
            choice(
                "research_order",
                "Research's order",
                "Research's ranking stands.",
            ),
        ),
        default=(
            "The original first: a tag year or chart folder that dates the original hit is "
            "strong evidence that the file is that original, not a later re-recording or "
            "reissue."
        ),
        example=(
            'A file tagged 1969 in a "Billboard Hot 100 1969" folder was researched to the '
            "act's 1990 acoustic re-recording first and the 1969 single second. With The "
            "original first the 1969 single leads; with Research's order the re-recording "
            "leads, for Review."
        ),
        interactions=(
            "The accuracy engine (Recordings the resolver may read) still compares the file's "
            "own version first; the version tolerance decides what counts as the file's "
            "recording. " + _STAMP
        ),
        when_to_change=(
            "Choose Research's order when your files' tag years are often a compilation's year "
            "rather than the song's."
        ),
        safety=_SAFE,
    ),
    "album_choice_title_song_soundtrack": SettingDetails(
        decides=(
            "A title song a performer sings on a film soundtrack credited to the score's composer, "
            "as Shirley Bassey's \"Goldfinger\" on John Barry's, takes the soundtrack with album "
            "artist Various Artists or is filed under the composer. The one-composer soundtrack "
            "rule (Film soundtrack by one composer) credits such a soundtrack to its composer for "
            "every song. By default a title song by another performer (its title names the film, "
            "or the soundtrack is a James Bond film's), which the performer also released under "
            "its own name, is the soundtrack's with album artist Various Artists. A film musical's "
            "songs sung only on the soundtrack (playback or cast singers) stay with the "
            "one-composer soundtrack rule. " + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists · Recommended",
                'The soundtrack with album artist Various Artists, marked "title song by another '
                "performer on a soundtrack credited to its composer; album artist Various "
                'Artists".',
            ),
            choice(
                "composer",
                "The composer",
                "The one-composer soundtrack rule's composer for every song of the soundtrack.",
            ),
        ),
        default=(
            "Various Artists: a title song by another performer is not the composer's "
            "recording, so the soundtrack is filed like any soundtrack of several performers, "
            "as for the James Bond title songs."
        ),
        example=(
            'Shirley Bassey\'s "Goldfinger" (1964) is on the Goldfinger soundtrack, credited to '
            "John Barry, and on her own single. With Various Artists the song takes "
            '"Goldfinger (Original Motion Picture Soundtrack)", album artist Various Artists; with '
            "The composer it is filed under John Barry."
        ),
        interactions=(
            "The one-composer soundtrack rule (Film soundtrack by one composer) must give the "
            "composer for this rule to matter; the cast-album rule (Soundtrack credited to "
            "composers) keeps stage cast albums Various Artists. " + _STAMP
        ),
        when_to_change=(
            "Choose The composer to file every song of a composer's soundtrack under the composer."
        ),
        safety=_SAFE,
    ),
    "album_choice_soundtrack_edit_single": SettingDetails(
        decides=(
            "When the act's single shortly preceded a soundtrack whose every recording of the song "
            "is at least 10 seconds and 5% shorter than the file, research ranks that single first "
            "or the month tie's soundtrack. The unordered single-and-soundtrack rule (Single and "
            "soundtrack the day cannot order) gives a single and a soundtrack of the same month "
            "the soundtrack. By default the full version takes the single. " + _RESEARCH
        ),
        options=(
            choice(
                "single",
                "The single · Recommended",
                'The single counts first for the full version, marked "the soundtrack carried '
                'only edits; the full version takes the single before it".',
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The month tie of the unordered single-and-soundtrack rule gives the soundtrack.",
            ),
        ),
        default=(
            "The single: the soundtrack never carried the full version, so the single is the "
            "full version's first release, as for Melanie B's \"Word Up\"."
        ),
        example=(
            'Melanie B\'s "Word Up" single (1999-06) came about two weeks before the Austin '
            "Powers: The Spy Who Shagged Me soundtrack (1999-06), which carried only an edit. "
            "With The single the full version takes the single; with The soundtrack the month tie "
            "gives the soundtrack."
        ),
        interactions=(
            "The lead-single rule (Lead single before its soundtrack) gives a single dated "
            "before the soundtrack the single anyway; the unordered single-and-soundtrack "
            "rule (Single and soundtrack the day cannot order) decides the other month ties. "
            + _STAMP
        ),
        when_to_change=(
            "Choose The soundtrack to let the unordered single-and-soundtrack rule decide every "
            "month tie."
        ),
        safety=_SAFE,
    ),
    "album_choice_studio_cast_album": SettingDetails(
        decides=(
            "When MusicBrainz types a release Album, credits its singers and its titles or "
            'disambiguation say "studio cast", "original cast", "cast recording" or "Broadway", '
            "its album artist is Various Artists, like the stage cast album, or the singers. The "
            "cast-album rule (Soundtrack credited to composers) keeps a cast album typed as a "
            "soundtrack Various Artists. By default a studio-cast album is credited to Various "
            "Artists as well. " + _RESEARCH
        ),
        options=(
            choice(
                "various_artists",
                "Various Artists · Recommended",
                'Album artist Various Artists, marked "studio cast album; album artist Various '
                'Artists".',
            ),
            choice(
                "release_credit",
                "Its own credit",
                "The album's credit (the singers).",
            ),
        ),
        default=(
            "Various Artists: a studio-cast album is a cast recording of a show, filed like the "
            "show's stage cast album, as for \"Bali Ha'i\"."
        ),
        example=(
            '"Bali Ha\'i" from a South Pacific studio cast recording, credited on MusicBrainz to '
            "its leading singers. With Various Artists the album artist is Various Artists, as "
            "for the show's stage cast album; with Its own credit it is filed under the singers."
        ),
        interactions=(
            "The cast-album rule (Soundtrack credited to composers) decides cast albums typed "
            "as soundtracks; the concept-album rule (Concept albums) concept albums. " + _STAMP
        ),
        when_to_change="Choose Its own credit to file cast recordings under their singers.",
        safety=_SAFE,
    ),
    "album_choice_edit_b_side_parent": SettingDetails(
        decides=(
            "A soundtrack edit, at least 10 seconds and 5% shorter than the act's full studio "
            "take, whose full take first came out as a B-side before the soundtrack, takes that "
            "single or the soundtrack. A B-side here is the act's single titled for another song. "
            "By default the edit takes the B-side single, its parent. The proposal is built from "
            "MusicBrainz release chronology and waits for Review. " + _RESEARCH
        ),
        options=(
            choice(
                "b_side_single",
                "The B-side single · Recommended",
                'The single that first carried the full take, marked "an edit whose full take '
                'was first released as a B-side takes that single" (Review).',
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The soundtrack the edit's own recording first appeared on, as research ranks it.",
            ),
        ),
        default=(
            "The B-side single: an edit is filed with its parent recording, and the full take "
            'first came out on that single, as for Roxy Music\'s "Lover".'
        ),
        example=(
            'Roxy Music\'s "Lover" was first released as a B-side; a film soundtrack later '
            "carried an edit of it. A file of the soundtrack edit takes the B-side's single with "
            "The B-side single; with The soundtrack it takes the soundtrack."
        ),
        interactions=(
            "The B-side rule (B-side before a soundtrack) decides a full take's own B-side; "
            "the edit-album rule (Edit's album) an edit of an album track. " + _STAMP
        ),
        when_to_change="Choose The soundtrack to file soundtrack edits with their soundtrack.",
        safety=_SAFE,
    ),
    "album_choice_long_version": SettingDetails(
        decides=(
            'The album of a long version (the file\'s title or name says "Long Version", '
            '"Long Mix", "Extended Version", "12" Version" or "Full Length Version"): '
            "the recordings of the song by the act of the file's length (those titled as a long "
            "version when any are). By default it takes the single that carried it when it was "
            "released as a single, else the compilation it first appeared on. A first release on "
            "an album leaves research's order. The proposal waits for Review. " + _RESEARCH
        ),
        options=(
            choice(
                "first_release",
                "Its first release · Recommended",
                'The single, else the first compilation, marked "long version takes the release '
                'it first appeared on" (Review).',
            ),
            choice(
                "research_order",
                "Research's order",
                "Research's ranking stands.",
            ),
        ),
        default=(
            "Its first release: a long version is a recording of its own, so it takes the "
            "release it first appeared on, as for Der Kommissar's long version."
        ),
        example=(
            '"Der Kommissar (Long Version)" first appeared on a compilation, never as a single. '
            "With Its first release it takes that compilation; with Research's order it takes "
            "the album of the short version."
        ),
        interactions=(
            "A remix (Remix on a hits collection) and an edit (Edit's album) follow their own "
            "rules. " + _STAMP
        ),
        when_to_change="Choose Research's order to keep long versions with the album version.",
        safety=_SAFE,
    ),
    "album_choice_classical_va_copy": SettingDetails(
        decides=(
            "A classical excerpt (a work's movement, chorus or aria by its title, with a "
            "classical performer or composer in the credit or a classical genre) whose leading "
            "proposal is a Various Artists set that stands only on an approved library copy "
            "(the copy's own values, a copy that settled or confirmed it, or a byte-identical "
            "twin written there). By default it is held until the original recording is "
            "matched; a twin written on a VA set is not carried, so the file is researched. "
            + _RESEARCH
        ),
        options=(
            choice(
                "hold_until_original",
                "Hold until the original is matched · Recommended",
                'Marked "classical excerpt kept only by an approved copy on a Various Artists '
                'set; hold until the original recording is matched"; Full Auto holds the whole '
                "track.",
            ),
            choice(
                "keep_with_copy",
                "Keep the copy's set",
                "The VA set the approved copy sits on.",
            ),
        ),
        default=(
            "Hold until the original is matched: a classical sampler carries excerpts of "
            "recordings released elsewhere, so an approved copy there does not prove the "
            "original, as for a Hallelujah Chorus kept on a sampler."
        ),
        example=(
            "A Hallelujah Chorus by a choir was kept on a VA classical sampler because its "
            "approved twin sat there. With Hold until the original is matched it waits until the "
            "choir's own recording is found; with Keep the copy's set it stays on the sampler."
        ),
        interactions=(
            "The VA-copy evidence rule (Approved copy on a VA compilation) makes a VA copy no "
            "evidence for any song; this rule holds a classical excerpt as well. " + _STAMP
        ),
        when_to_change="Choose Keep the copy's set to accept classical samplers as approved.",
        safety=_SAFE,
    ),
}

__all__ = ["DETAILS"]
