"""Explanations of Settings > Naming: the rules for demo albums, score cues, BBC recordings,
remix albums, radio edits of a collection's later track, foreign editions and B-sides first on a
bonus disc; approved fingerprint twins' decisions and precise dates; the release's album credit
and ambiguous track positions; and the spelling and Various Artists authorities of the
approved-contradictions and spelling-splits audits.

Each rule is a selectable setting whose default is the library policy (research reads it through
``application/release_policy.AlbumChoicePolicy``; docs/album-choice-rules.md, "Every rule and its
setting", lists every rule with its code). The settings let research decide cases a reviewer
would otherwise decide by hand.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_RESEARCH = (
    "Deep Research reads it when it orders a recording's releases (Process To Approval, Deep "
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
_BUILT = (
    "When research had no proposal of the release the rule chooses, the proposal is built from "
    "MusicBrainz's release chronology without a track position and is marked for Review as a "
    "proposal built from that chronology; Full Auto writes only what research itself proposed."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)
_AUDIT_SAFE = (
    "The audit is read-only. A rewrite is written only through approved contradictions "
    "rewrite preview and confirmation with Approved copies a later decision contradicts set "
    "to Rewrite them in a follow-up: a reviewer approval of values per copy, the Apply path's "
    "backup, staged copy, verification and journal, the file name and folder kept. An item "
    "that needs review is never proposed and never written."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_demo_album": SettingDetails(
        decides=(
            "Whether an act's own demo album counts as its album: a release MusicBrainz types "
            'Album with the secondary type Demo, or one titled as demos ("Demos 2004"), credited '
            "to the act. By default it counts as the album unless a later regular album of the "
            "act replaces it with the same songs: a later Album of the act, without the Demo type "
            "and no compilation, that carries the song and, when both tracklists can be read, at "
            "least half of the demo's songs. " + _RESEARCH
        ),
        options=(
            choice(
                "album_unless_replaced",
                "Its album unless a later album replaces it · Recommended",
                "A demo album nothing replaced keeps the lead (marked \"the act's own demo album "
                'counts as its album; no later album replaced it"); one a later regular album '
                "replaced gives the lead to that album (marked \"the act's demo album was "
                'replaced by a later album with the same songs; that album leads").',
            ),
            choice(
                "always_album",
                "Always its album",
                "A demo album is an album like any other, in research's usual ranking.",
            ),
            choice(
                "not_album",
                "Never its album",
                "A demo album never leads: the next proposal of the song that is no demo leads "
                "when research has one.",
            ),
        ),
        default=(
            "Its album unless a later album replaces it: a demo album is the act's own first "
            "release of its songs, unless the act later issued the same songs on a regular "
            'album, which then stands as their album; Full Blown Rose\'s "Demos 2004" was never '
            "replaced."
        ),
        example=(
            'Full Blown Rose released "Demos 2004" and no later album carried those songs, so a '
            'file of one of them keeps "Demos 2004" as its album. A band whose demo album was '
            "re-recorded as its debut LP the next year gives a file of a demo song the debut LP. "
            "With Always its album both keep the demo; with Never its album the demo gives way to "
            "any other release of the song."
        ),
        interactions=(
            "The later album must be the act's own (not Various Artists, no compilation or live "
            "album). The singles rules still apply to a single before either album. "
            + _BUILT
            + " "
            + _STAMP
        ),
        when_to_change=(
            "Choose Always its album to keep every demo album, or Never its album to skip demo "
            "albums whenever research knows another release of the song."
        ),
        safety=_SAFE,
    ),
    "album_choice_score_cue_soundtrack": SettingDetails(
        decides=(
            "An instrumental piece credited to the film's composer, first on a Various Artists "
            "song soundtrack and then on the composer's score album, keeps album artist Various "
            "Artists or moves under the composer's name. The score album, credited to the composer "
            "alone, counts as the composer's artist album under the artist-soundtrack rule "
            "(Soundtrack credited to the artist), so the VA-originals rule (Soundtrack or "
            "compilation original) would give the cue to that later album. By default the cue "
            "keeps the Various Artists soundtrack. " + _RESEARCH
        ),
        options=(
            choice(
                "va_soundtrack",
                "The Various Artists soundtrack · Recommended",
                "The song soundtrack that first released the cue leads, album artist Various "
                'Artists, marked "score cue first on a Various Artists song soundtrack; the '
                "composer's later score album does not replace it\".",
            ),
            choice(
                "score_album",
                "The composer's score album",
                "The composer's score album counts as the composer's later artist album and takes "
                "the cue.",
            ),
        ),
        default=(
            "The Various Artists soundtrack: the cue first came out there, and the composer's "
            "later score album of the same film does not change its first release."
        ),
        example=(
            "A composer's cue appears first on the film's Various Artists song soundtrack and a "
            "year later on the composer's own score album of the same film. With The Various "
            "Artists soundtrack the cue keeps the song soundtrack and album artist Various "
            "Artists; with The composer's score album it moves to the score album under the "
            "composer's name."
        ),
        interactions=(
            "Both releases must carry the same recording, the score album must be a "
            "soundtrack credited to the recording's own artist (the artist-soundtrack rule, "
            "Soundtrack credited to the artist) of the same film (or titled as a score) and "
            "come out after the Various Artists soundtrack. The archival-score rule (Archival "
            "score album) keeps the original soundtrack for any song when the score is "
            "decades later; this rule covers a score cue whenever the score came, so the "
            "archival-score rule's alternative (the archival score counts) takes effect for a "
            "score cue only with The composer's score album. " + _BUILT + " " + _STAMP
        ),
        when_to_change=(
            "Choose The composer's score album to file score cues under their composer's score "
            "albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_bbc_session_soundtrack": SettingDetails(
        decides=(
            "A BBC radio session take first on a Various Artists soundtrack and then on the act's "
            'BBC album, such as "The Peel Sessions", goes to the soundtrack or that album, as '
            "the choice decides. MusicBrainz types such albums Live or Compilation, so research "
            "ranks the soundtrack first. By default the act's BBC Sessions album takes the "
            "recording when it arrives within one year of the soundtrack, else the soundtrack "
            "keeps it. " + _RESEARCH
        ),
        options=(
            choice(
                "bbc_album_within_year",
                "The BBC album within a year, else the soundtrack · Recommended",
                "A BBC album released within a year (365 days; one calendar year when only years "
                'are known) after the soundtrack leads, marked "archival BBC recording; the '
                "act's BBC Sessions album within a year of the soundtrack leads\". A later one "
                "leaves the soundtrack leading, marked as kept.",
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The soundtrack that first released the recording keeps the lead, as research "
                "ranks it.",
            ),
            choice(
                "bbc_album",
                "The BBC album however late",
                "The act's BBC album leads however long after the soundtrack it came out.",
            ),
        ),
        default=(
            "The BBC album within a year, else the soundtrack: a BBC album that closely follows "
            "the soundtrack is the act's own release of the session, while one years later does "
            "not displace the recording's established first release."
        ),
        example=(
            "A band's BBC session take of a song appears on a film's Various Artists soundtrack "
            "in March and on the band's own BBC Sessions album in November of the same year: the "
            "file goes to the BBC Sessions album. Had the BBC album come out three years later, "
            "the file would keep the soundtrack."
        ),
        interactions=(
            "Only the same recording counts (its MusicBrainz recording on both releases); a "
            "studio recording of the song is no BBC recording. The BBC album must be credited to "
            "the act. " + _BUILT + " " + _STAMP
        ),
        when_to_change=(
            "Choose The soundtrack to keep every such recording with its soundtrack, or The BBC "
            "album however late to file all of them with the act's BBC albums."
        ),
        safety=_SAFE,
    ),
    "album_choice_remix_album": SettingDetails(
        decides=(
            'Whether the act\'s remix album counts as "the later album" of a remix first '
            "released on the act's single. Under the singles rule a single later collected on an "
            "album takes that album; a remix album (MusicBrainz secondary type Remix) otherwise "
            "counts as a compilation, so the remix keeps its single. By default a remix album "
            "counts as the later album. " + _RESEARCH
        ),
        options=(
            choice(
                "later_album",
                "The remix album · Recommended",
                "The act's remix album that carries the same remix recording after its single "
                "leads, marked \"remix first released on a single; the act's later remix album "
                'counts as the later album".',
            ),
            choice(
                "single",
                "The single",
                "The remix keeps its single.",
            ),
        ),
        default=(
            "The remix album: it is the act's own album of its remixes, so a remix collected "
            "there follows the singles rule like any single later collected on an album."
        ),
        example=(
            "A dance act releases a club remix on a 12-inch single in May and the same remix on "
            "its remix album in October. With The remix album the file of that remix takes the "
            "remix album; with The single it keeps the 12-inch single."
        ),
        interactions=(
            "Applies only to a remix recording (its title or MusicBrainz disambiguation names "
            "a remix or mix) whose leading proposal is the act's single, and only to the same "
            "recording on the remix album. Follows the singles settings: with Single later on "
            "an album set to The single when the album came much later, or a remix album more "
            "than Much later album later under Album years after the single set to Keep the "
            "single, the single stays. " + _BUILT + " " + _STAMP
        ),
        when_to_change="Choose The single to keep remixes with the singles that introduced them.",
        safety=_SAFE,
    ),
    "album_choice_radio_edit_collection": SettingDetails(
        decides=(
            "Baz Luhrmann's 1999 radio-edit single \"Everybody's Free (To Wear Sunscreen)\", "
            "added to his 1998 collection only in its 1999 edition, can take that collection, "
            "dated 1998, or stay on the single. Without this rule the radio edit keeps its "
            "single, because the collection's original edition lacks the track. By default the "
            "collection takes it. " + _RESEARCH
        ),
        options=(
            choice(
                "collection",
                "The collection · Recommended",
                "The act's collection leads, marked \"radio edit of a track the act's "
                'collection added in a later edition; the collection leads"; dated as Song '
                "added on a later main edition says (the collection's original date by "
                "default).",
            ),
            choice(
                "single",
                "The single",
                "The radio edit keeps its single.",
            ),
        ),
        default=(
            "The collection: it is the act's own album of the track, and an edition that added "
            "the track later is still that album, as for Baz Luhrmann's \"Everybody's Free (To "
            'Wear Sunscreen)".'
        ),
        example=(
            "Baz Luhrmann's \"Everybody's Free (To Wear Sunscreen)\" came out as a radio-edit "
            'single in 1999; his collection "Something for Everybody" (1998) added the track '
            "only in its 1999 edition. With The collection the radio edit takes Something for "
            "Everybody, dated 1998; with The single it keeps the 1999 single."
        ),
        interactions=(
            "The file must be a radio edit (its title, file name or recording says radio edit, "
            "radio version or single edit), research's lead the act's single, and the collection "
            "the act's own (not Various Artists) carrying the song only on editions after its "
            "first release. " + _BUILT + " " + _STAMP
        ),
        when_to_change="Choose The single to keep radio edits with their singles.",
        safety=_SAFE,
    ),
    "album_choice_foreign_edition_album": SettingDetails(
        decides=(
            'Jet\'s "Hey Kids", first on a Various Artists soundtrack and later on Shine On only '
            "in its US edition, can take that country's edition with its own release, date and "
            "position, or keep the soundtrack. The bonus-track rule (Bonus-track album) counts "
            "such an edition like a bonus-only edition and keeps the Various Artists original. By "
            "default the foreign edition is used, overriding the VA original. " + _RESEARCH
        ),
        options=(
            choice(
                "foreign_edition",
                "That foreign edition · Recommended",
                "The earliest foreign edition that carries the song leads, with its own release, "
                "date and position, marked \"the act's later album carries the song only on a "
                'foreign edition; that edition is its album".',
            ),
            choice(
                "keep_va_original",
                "Keep the Various Artists original",
                "The soundtrack or compilation keeps the lead, as the bonus-track rule gives a "
                "bonus-only album.",
            ),
        ),
        default=(
            "That foreign edition: the song is on the act's own album in that country, and the "
            "act's later album outranks a Various Artists original, as for Jet's \"Hey Kids\"."
        ),
        example=(
            "Jet's \"Hey Kids\" came out first on a Various Artists soundtrack; the band's album "
            "Shine On carries it only on its US edition, the original Australian edition lacks "
            "it. With That foreign edition the file takes the US edition of Shine On; with Keep "
            "the Various Artists original it keeps the soundtrack."
        ),
        interactions=(
            "Needs the album's editions from MusicBrainz: every edition carrying the song is "
            "of another country than the earliest edition, which lacks it. A later edition of "
            "the original country is the album-edition rule's case (Album edition after a "
            "soundtrack). " + _STAMP
        ),
        when_to_change=(
            "Choose Keep the Various Artists original to keep such songs on their soundtrack or "
            "compilation."
        ),
        safety=_SAFE,
    ),
    "album_choice_bonus_disc_b_side": SettingDetails(
        decides=(
            "A track first sold on a special edition's extra disc, as Moby's \"Whispering Wind\" "
            "on disc 2 of Play, takes either that edition's title, date, disc and track or the "
            "act's later B-sides collection. Research ranks the collection, the later release, "
            "first; by default the special edition leads. " + _RESEARCH
        ),
        options=(
            choice(
                "special_edition",
                "The special edition · Recommended",
                "The special edition leads with its own title, date, disc and track, marked "
                "\"B-side first sold on a special edition's bonus disc; that edition leads over "
                'the later B-sides collection".',
            ),
            choice(
                "b_sides_collection",
                "The B-sides collection",
                "The B-sides collection keeps the lead, as research ranks it.",
            ),
        ),
        default=(
            "The special edition: it sold the B-side first, so it is the B-side's first release, "
            'as for Moby\'s "Whispering Wind".'
        ),
        example=(
            'Moby\'s "Whispering Wind" was first sold on the bonus disc of a special edition of '
            "Play and later on a B-sides collection. With The special edition the file takes that "
            "edition, its disc 2; with The B-sides collection it takes the collection."
        ),
        interactions=(
            "The same recording must sit on a disc after the first of an edition of the act's "
            "album, dated before the collection, and research's lead must be the act's "
            "collection. The hits-collection bonus-disc rule (Hits collection's bonus disc) "
            "covers a take only on a hits collection's own bonus disc. " + _STAMP
        ),
        when_to_change="Choose The B-sides collection to file such B-sides with the collection.",
        safety=_SAFE,
    ),
    "album_choice_twin_decision_lead": SettingDetails(
        decides=(
            "Whether research proposes the decision of the file's approved twins: other "
            "Library files whose stored fingerprint matches the file's (bit error 0.15 or "
            "less, aligned over Fingerprint alignment window) and whose metadata BeatNeat "
            "wrote or a reviewer kept. The twins' decision follows the "
            "approved-contradictions audit's authority: no compilation decides, the first "
            "artist album wins, a single or Various Artists original only by the singles and "
            "VA-originals settings, unavailable files excluded. Reviewers often copy such an "
            "earlier decision by hand; this setting lets research propose it. " + _RESEARCH
        ),
        options=(
            choice(
                "lead_when_consistent",
                "Lead when it agrees with research · Recommended",
                "The decision (album, album artist, date, track and disc, release) leads when "
                "research's own lead names the same release group or has no proven recording, "
                'marked "the decision of approved fingerprint twins leads: no compilation '
                'decides, the first artist album wins"; otherwise it is offered second for '
                "Review (moderate).",
            ),
            choice(
                "offer_only",
                "Offer it for Review",
                "The decision is always offered second, marked for Review; research's lead "
                "stays first.",
            ),
            choice(
                "off",
                "Do not propose it",
                "Research proposes nothing from twins; the approved copies' fingerprint check "
                "(Unresolved rows against library copies) still compares unresolved rows.",
            ),
        ),
        default=(
            "Lead when it agrees with research: research then proposes what the Library already "
            "decided for the same recording, while a disagreement still goes to Review."
        ),
        example=(
            "A new copy of a song whose two approved copies were written to the act's 1987 album "
            "with the date 1987-11-01: research leads with the same album but the year only. With "
            "Lead when it agrees with research the twins' decision leads with the full date and "
            "position; with Offer it for Review it is shown second; with Do not propose it a "
            "reviewer copies the decision by hand."
        ),
        interactions=(
            "Twins that disagree, or a twin on a compilation against the others, never lead: "
            "they are reported (`twin_conflict`) and the row waits for Review. Twin's precise "
            "date fills a year-only date from the twins. " + _STAMP
        ),
        when_to_change=(
            "Choose Offer it for Review to see twins' decisions without letting them lead, or Do "
            "not propose it to research each copy on its own."
        ),
        safety=_SAFE,
    ),
    "album_choice_twin_precise_date": SettingDetails(
        decides=(
            "When research dates a proposal 1987 only and the approved twins of the same release "
            "group say 1987-11-01, the proposal can take the full date, unless the twins disagree "
            "or give another year. The precise-date rule (Fuller date no source contradicts) keeps "
            "the more precise of two uncontradicted dates from the catalogs; this setting extends "
            "it to approved twins. Copying a twin's precise date is a common reviewer correction, "
            "which this setting makes unnecessary. " + _RESEARCH
        ),
        options=(
            choice(
                "fill_year_only",
                "Fill a year-only date · Recommended",
                "A proposal dated by the year alone takes the twins' full date of the same "
                "release and year, marked \"a fingerprint twin's decision of the same release "
                'gives the precise release date".',
            ),
            choice(
                "off",
                "Keep the year",
                "The proposal keeps its year; the twins' date is not used.",
            ),
        ),
        default=(
            "Fill a year-only date: the approved twin of the same release already carries the "
            "full date and nothing contradicts it, as the precise-date rule does for catalog "
            "dates."
        ),
        example=(
            "Research proposes Paul Carrack's album dated 1987 while the approved twins of the "
            "same release say 1987-11-01: with Fill a year-only date the proposal takes "
            "1987-11-01; with Keep the year it stays 1987."
        ),
        interactions=(
            "Only the same release group and the same year: a twin's date of another year or "
            "release never changes a proposal. Twins that disagree on the date give none. " + _STAMP
        ),
        when_to_change="Choose Keep the year to date proposals only from research's sources.",
        safety=_SAFE,
    ),
    "album_artist_joint_track_credit": SettingDetails(
        decides=(
            "Plex files each album by its album artist, so a duet or collaboration such as "
            '"Under Pressure" either stays with the rest of its artist album or shows up in '
            "Plex as a second album. Following the written artist would give Hot Space album "
            'artist Queen & David Bowie for "Under Pressure". By default the album artist is '
            "the release's own artist credit (MusicBrainz's release credit), in the Library's "
            "spelling; the track's joint credit stays the track artist. Read by research, Review "
            "Apply, Full Auto and the desktop's manifest."
        ),
        options=(
            choice(
                "release_credit",
                "The release's credit · Recommended",
                "The album artist is the release's credit (Queen) when the release is an artist "
                "album (not Various Artists, no split single) and the track's credit names it "
                "among several acts; a duet album credited to both keeps the joint credit.",
            ),
            choice(
                "track_credit",
                "The track's credit",
                "The album artist follows the track's credit, joint credits included.",
            ),
        ),
        default=(
            "The release's credit: Plex files an album by its album artist, so a track with a "
            "joint credit would otherwise split from the rest of its album."
        ),
        example=(
            '"Under Pressure" on Queen\'s Hot Space (1982) is credited Queen & David Bowie. With '
            "The release's credit the file is written artist Queen & David Bowie, album artist "
            "Queen, so Plex files it under Hot Space with the rest of the album; with The track's "
            "credit the album artist is Queen & David Bowie and Plex shows a second Hot Space."
        ),
        interactions=(
            "A soundtrack or compilation credited to Various Artists keeps Various Artists; "
            "the split-single rule (Single split between two acts) decides a split single; "
            "the plain name of the accompaniment-credit rule (Orchestra in the album artist) "
            "and the artist-name authority still apply to the release's credit. A reviewer's "
            "own album-artist value is written as it stands."
        ),
        when_to_change=(
            "Choose The track's credit only to keep joint credits as album artists on purpose."
        ),
        safety=_SAFE,
    ),
    "album_choice_track_position_ambiguous": SettingDetails(
        decides=(
            "Whether a track number is written when the song's original editions (the album's "
            "first-year editions that carry it) number it differently: an edition that inserts "
            "tracks or reorders the programme gives the song another position. Read by research "
            "when it positions a proposal."
        ),
        options=(
            choice(
                "omit",
                "No track number · Recommended",
                "No position is proposed, marked `track_position_ambiguous`; the write "
                "follows Track numbers on album change (clears the old numbers when the album "
                "changes).",
            ),
            choice(
                "first_edition",
                "The first edition's number",
                "The earliest edition's position is proposed.",
            ),
        ),
        default=(
            "No track number: the original editions disagree on the position, so no number is "
            "proven for the song, as for albums such as Glitter or In Search Of..."
        ),
        example=(
            "A song is track 5 on an album's first CD edition and track 6 on its Japanese edition "
            "of the same year, which adds a track before it. With No track number neither is "
            "written; with The first edition's number track 5 is."
        ),
        interactions=(
            "Positions are compared across discs as one running order, so a double LP and a "
            "single CD of the same programme agree. Track position of an original decides "
            "which edition's position a later reissue takes. " + _STAMP
        ),
        when_to_change="Choose The first edition's number to always write a position.",
        safety=_SAFE,
    ),
    "approved_contradictions_spelling": SettingDetails(
        decides=(
            "Which spelling Finding contradicting approvals proposes when approved copies of "
            "one recording differ in an album-artist or album-title spelling, and the "
            "spelling an album change carries. The Library's majority is often raw, badly "
            'cased tagging: it would turn The Go-Go\'s into "Go-Go\'s", "Beauty and the Beat" '
            'into "Beauty And The Beat", and "Billy Vaughn" into "Billy Vaughn and His '
            'Orchestra" against the accompaniment-credit rule (Orchestra in the album '
            "artist). By default the audit orders the spelling authorities, and each item "
            "names the one that gave its spelling (`spelling_basis`)."
        ),
        options=(
            choice(
                "authority",
                "The name authority and the release's title · Recommended",
                "Album artists: the accompaniment-credit rule's plain name first names the "
                "act (with Orchestra in the album artist set to The plain Plex name), then a "
                "user override of the artist-name authority, the band's preferred spelling "
                "(Band's preferred spellings, which puts it ahead of Plex), the authority's "
                "recorded spelling (the Plex name when Plex decided it), else the plain name "
                "(`name_authority`, `preferred_spelling`, `plain_name`). Album titles: the "
                "release's own title, the album of research's applied MusicBrainz candidates "
                "for the album's copies under the release-title rule (`release_title`); the "
                "Library's majority only breaks a tie between two such titles "
                "(`library_majority_tie_break`), so a case-only majority never outranks it. A "
                "spelling difference without an authority is not proposed "
                "(`spelling_without_authority` counts them) and never rides along with an "
                "album change: a copy moved to another album keeps its own album-artist "
                "spelling then.",
            ),
            choice(
                "library_majority",
                "The Library's majority",
                "The Library's majority spelling of the album and album artist (the album "
                "artist: the artist-name authority's recorded spelling first), a spelling "
                "difference riding along with an album change.",
            ),
        ),
        default=(
            "The name authority and the release's title: the Library's majority often reflects "
            "raw, badly cased tags, while the authorities give the act's own name and the "
            "spelling printed on the release."
        ),
        example=(
            'Approved copies of The Go-Go\'s "We Got the Beat" are tagged album artist '
            "\"Go-Go's\" (most) and \"The Go-Go's\" (the artist-name authority's spelling, Plex's "
            'name), album "Beauty And The Beat" (most) and "Beauty and the Beat" (the title of '
            "the MusicBrainz release research applied). With The name authority the audit "
            "proposes The Go-Go's and Beauty and the Beat, and without an authority it proposes "
            "no spelling; with The Library's majority it proposes Go-Go's and Beauty And The "
            'Beat. A copy credited "Billy Vaughn and His Orchestra" is proposed "Billy '
            'Vaughn" (the plain name), never the other way round.'
        ),
        interactions=(
            "Artist name spelling, Band's preferred spellings and Orchestra in the album "
            "artist give the artist authorities; Album title source names research's release "
            "titles; Contradiction audit Various Artists copies decides which Various Artists "
            "copies may decide; Spelling split proposals applies the same order to Finding "
            "spelling splits."
        ),
        when_to_change=(
            "Choose The Library's majority to propose the spelling most of the Library's copies "
            "use, without the authorities."
        ),
        safety=_AUDIT_SAFE,
    ),
    "approved_contradictions_va_authority": SettingDetails(
        decides=(
            "In the contradiction audit, a soundtrack or compilation copy can decide the other "
            "copies' album when research marked it the original or it is dated no later than the "
            "act's dated album or single copies. Taking a Various Artists album as the original "
            "whenever no copy on the act's own album is dated before it, also when no artist copy "
            "is dated at all, lets a compilation decide, and copies are then proposed onto a "
            'Various Artists album ("Relax" onto "Maximum Joy"). By default the audit requires '
            "proof."
        ),
        options=(
            choice(
                "proven_original",
                "Only a proven original · Recommended",
                "A Various Artists copy decides only when research marked its album as the song's "
                "original (the VA-original mark), or it is dated no later than every dated copy "
                "of the recording on the act's own album or single and at least one such copy "
                "exists (a copy of the same album under the act's name proves nothing, unless it "
                "is the act's single titled as the song); any other Various Artists copy is a "
                "compilation and decides nothing, so no item is "
                "proposed onto a Various Artists album without a proven original.",
            ),
            choice(
                "dated_original",
                "When no artist copy is dated before it",
                "A Various Artists copy decides when no copy on the act's own album is dated "
                "before it, also without any dated artist copy.",
            ),
        ),
        default=(
            "Only a proven original: a compilation gathers songs released elsewhere, so a "
            "Various Artists copy decides only with proof that its album is the song's original."
        ),
        example=(
            'Approved copies of Frankie Goes to Hollywood\'s "Relax" sit on two Various Artists '
            'compilations, "Maximum Joy" and a later one, and no copy is on the band\'s own '
            "album. With Only a proven original neither compilation decides and nothing is "
            "proposed; with When no artist copy is dated before it the audit proposes moving the "
            'other copy onto "Maximum Joy". A soundtrack research marked as the original still '
            "decides for a later hits compilation's copy."
        ),
        interactions=(
            "Soundtrack or compilation original still decides whether a proven Various "
            "Artists original outranks a later artist album; a copy on the act's own album is "
            "never proposed onto a Various Artists album (`needs_review`)."
        ),
        when_to_change=(
            "Choose When no artist copy is dated before it to let a Various Artists copy decide "
            "whenever no copy on the act's own album is dated before it."
        ),
        safety=_AUDIT_SAFE,
    ),
    "spelling_splits_authority": SettingDetails(
        decides=(
            "Which spelling Finding spelling splits proposes when a written file's album, "
            "album artist or artist differs from Plex's only by spelling. Always proposing "
            "Plex's spelling goes wrong twice: a file can already carry the release's own "
            "form while Plex followed unreviewed copies (High School Musical's colon form), "
            "and where Plex split one album into two spellings (Miss E …So Addictive) each "
            "half would be proposed the other half's spelling. By default the audit applies "
            "the contradictions audit's authority order; each field names its `basis`."
        ),
        options=(
            choice(
                "release_title",
                "The release's title first · Recommended",
                "Album titles: the release's own title (research's applied MusicBrainz "
                "candidates for the album's copies, the Library's majority breaking a tie). A "
                "file already in that title is kept (`release_title_kept`, never proposed); "
                "another is proposed the release's title (`release_title`). Without a release "
                "title Plex's spelling is proposed (`plex_spelling`), and where Plex split one "
                "album into two spellings at most one is proposed: the one most Library copies "
                "use, else none (`split_undecided`). Artists: the artist-name authority order "
                "of the contradictions audit (`name_authority`, `preferred_spelling`, "
                "`plain_name`; a file already in that spelling is kept), else Plex's name.",
            ),
            choice(
                "plex_spelling",
                "Plex's spelling",
                "Plex's spelling of each field.",
            ),
        ),
        default=(
            "The release's title first: the release's own title is the album's printed name, "
            "while Plex's spelling can come from unreviewed copies or a split album."
        ),
        example=(
            "A High School Musical track is tagged with the release's own colon form and Plex "
            "names the album with another colon style it took from several unreviewed copies. "
            "With The release's title first the file is listed as kept (`release_title_kept`) "
            "and nothing is written; with Plex's spelling the file is proposed Plex's spelling. "
            "Where Plex split Miss E \N{HORIZONTAL ELLIPSIS}So Addictive in two, only the files "
            "off the release's spelling are proposed."
        ),
        interactions=(
            "Contradiction audit spellings orders the same authorities for the contradictions "
            "audit; Band's preferred spellings and Orchestra in the album artist give the "
            "artist authorities. A file's rewrite is skipped when its write-time spelling "
            "convergence would write another value (`write_converges_elsewhere`)."
        ),
        when_to_change="Choose Plex's spelling to make the written files follow Plex's spelling.",
        safety=(
            "The audit is read-only. A rewrite is written only through spelling splits "
            "rewrite preview and confirmation (confirmation): a reviewer approval of values "
            "per file, the Apply path's backup, staged copy, verification and journal, the "
            "file name and folder kept, Undo per file. A credit (`credit_differs`) is never "
            "rewritten."
        ),
    ),
}
