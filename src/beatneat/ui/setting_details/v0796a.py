"""Explanations of the rules for a file's identity by length and fingerprint, long versions on a
same-year LP, remix-titled album versions, independent debuts, soundtrack songs an album added on
a reissue, outtakes on a remaster, original-edition album titles, implausible MusicBrainz dates
and singles in a composer soundtrack's month; the album artist of an artist album left as
Various Artists; the approved-contradictions audit's evidence, identity, album-rip, tape-rip and
regional-twin settings; and remasters as duplicate-quality evidence.

The research rules and the Various Artists album-artist rule are Settings > Naming rows below
the rule-conflict rows, the audit's rows sit below them, and the remaster rule is a Settings >
Library row of the duplicate quality (``ui/v0796a_settings.py``,
``ui/duplicate_quality_settings.py``).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_RESEARCH = (
    "Deep Research reads it when it orders and dates a recording's releases (Process To "
    "Approval, Deep Research, Process To Approval); the proposals it makes are what Review "
    "shows and what Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp, so after "
    "a change the next processing pass researches every track whose research is not settled "
    "under the new value. A saved research run from before these rules is researched again when "
    "one of these rules can change its lead."
)
_SAFE = (
    "The rule only orders, dates and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)
_AUDIT = (
    "Finding contradicting approvals reads it (read-only); approved contradictions rewrite "
    "preview and confirmation (Approved copies a later decision contradicts) write only what "
    "the audit proposes, each copy as a reviewer approval of values through the normal Apply "
    "path."
)
_AUDIT_SAFE = (
    "The audit is read-only; a rewrite is the confirmed preview and execute of Approved "
    "copies a later decision contradicts, each file written through the preview, a verified "
    "backup and Undo, the file name and folder kept. Nothing is ever deleted."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_length_fingerprint_identity": SettingDetails(
        decides=(
            "Which song a file is when its length and its fingerprint both match a recording "
            "of a song its tags, folder or file name do not name. By default the length and "
            "the fingerprint together are the stronger evidence and win. This refines the "
            "machine-renamed file-name rule (Machine-renamed file name: a machine-renamed "
            "file name follows the tags and the folder), which then applies only when the "
            "fingerprint's recording runs another length than the file. It also releases the "
            "identity check's hold (Fingerprint names another act): an AcoustID match naming "
            "another act that runs as long as the file (within 3 seconds, a score of 0.90 or "
            "more) leads research instead of holding the track for a listen. " + _RESEARCH
        ),
        options=(
            choice(
                "length_and_fingerprint",
                "The length and fingerprint · Recommended",
                "The fingerprint's song leads, marked \"the file's length and fingerprint name "
                'the song", with `rule_conflict` evidence naming this rule and the identity check '
                "or the machine-renamed file-name rule.",
            ),
            choice(
                "tags_and_folder",
                "The tags and folder",
                "The machine-renamed file-name rule and the identity check's hold decide, "
                "whatever the length says.",
            ),
        ),
        default=(
            "The length and fingerprint: two measurements of the audio that agree on one song "
            "are stronger evidence than names typed by a person or a renaming tool."
        ),
        example=(
            'Taylor Hicks: the tags and a "Billboard Hot 100 2006" folder say "Do I Make You '
            'Proud", the file name and an AcoustID match (0.99) say "The Distance". When The '
            "Distance's recording runs as long as the file, the length and fingerprint win: The "
            "Distance. With another length the machine-renamed file-name rule keeps the tags' "
            "song."
        ),
        interactions=(
            "Refines the machine-renamed file-name rule (Machine-renamed file name) and the "
            "identity check (Fingerprint names another act); Settings > Albums and releases > "
            "Rule conflicts lists both pairs with their winner. " + _STAMP
        ),
        when_to_change=(
            "Choose The tags and folder to hold every fingerprint conflict for a listen and keep "
            "the tags-and-folder answer even when the lengths agree."
        ),
        safety=_SAFE,
    ),
    "album_choice_long_version_lp": SettingDetails(
        decides=(
            "A long version on the act's LP and on a 12-inch single of the same year that names "
            'that LP, such as After the Fire\'s "Der Kommissar", is proposed under the LP or the '
            "single. By default it goes to the LP. It refines the long-version rule (Long version: "
            "a long version takes the compilation it first appeared on, or the single when it was "
            "released as one). " + _RESEARCH
        ),
        options=(
            choice(
                "lp",
                "The LP · Recommended",
                "An LP of the act dated in the 12-inch single's year or earlier leads, marked "
                '"long version on the act\'s same-year LP and a 12-inch single from it".',
            ),
            choice(
                "twelve_inch",
                "The 12-inch single",
                "The long-version rule decides: the single carrying the long version leads.",
            ),
        ),
        default=(
            "The LP: the 12-inch single presents the long version as the LP's, so the LP of the "
            "same year is its album; the alternative is the 12-inch single."
        ),
        example=(
            'After the Fire "Der Kommissar (Long Version)": on the LP ATF (1982-09) and the '
            "12-inch single (1982-11). With The LP the file takes ATF; with The 12-inch single "
            "it takes the single."
        ),
        interactions=(
            "Applies only while the long-version rule takes the first release (Long version "
            "set to Its first release); the rule-conflict detector lists this rule against "
            "the long-version rule. " + _STAMP
        ),
        when_to_change="Choose The 12-inch single to tag long versions with their 12-inch.",
        safety=_SAFE,
    ),
    "album_choice_near_match_remix_title": SettingDetails(
        decides=(
            "Whether the near-match mix rule (Soundtrack mix close to the album version: a "
            "soundtrack mix whose fingerprint is close to an album version takes that album) "
            "counts an album version the album titles a remix. By default it does: a remix "
            "title on the album's track is no reason to pass the album over, and the "
            "other-version mark that would demote it is dropped. " + _RESEARCH
        ),
        options=(
            choice(
                "closest_album",
                "The closest album version · Recommended",
                "The album version the mix is closest to leads even when titled a remix, marked "
                '"the album titles the closest version a remix".',
            ),
            choice(
                "not_remix",
                "Pass over a remix title",
                "A copy or album version whose title names a remix (or whose album is a remix "
                "album) is not taken as the closest album.",
            ),
        ),
        default=(
            "The closest album version: the fingerprint shows the album's track is the closest "
            "version of the mix, whatever its title says."
        ),
        example=(
            'Fuel "Won\'t Back Down" from the Daredevil soundtrack: its fingerprint is close to '
            'the copy titled "Won\'t Back Down (Remix)" on Natural Selection. With The closest '
            "album version it takes Natural Selection; with Pass over a remix title it stays on "
            "Daredevil."
        ),
        interactions=(
            "Extends the near-match mix rule (Soundtrack mix close to the album version); "
            "with Soundtrack mix close to the album version set to Its own release it has no "
            "effect (Rule conflicts calls it inert). " + _STAMP
        ),
        when_to_change="Choose Pass over a remix title to keep soundtrack mixes off remix tracks.",
        safety=_SAFE,
    ),
    "album_choice_independent_debut": SettingDetails(
        decides=(
            "When an album that replaced the act's independent debut carries at least half its "
            "songs in the same recordings, as To the Extreme (1990) did for Hooked (1989), a song "
            "takes one of the two. By default the independent debut counts as the original album. "
            "It stands beside the demo-album rule (Act's own demo album: a demo album gives way to "
            "the later album that carries its songs): a regular album is no demo. " + _RESEARCH
        ),
        options=(
            choice(
                "original_album",
                "The independent debut · Recommended",
                "The earlier album leads, marked \"the act's independent debut counts as the "
                'original album".',
            ),
            choice(
                "major_label_album",
                "The album that replaced it",
                "The later album carrying the same recordings leads, marked as the major-label "
                "album that replaced the debut.",
            ),
        ),
        default=(
            "The independent debut: it is a regular album that first released the recordings, "
            "so the later album carrying them does not replace it as the original."
        ),
        example=(
            'Vanilla Ice "Ice Ice Baby": Hooked (Ichiban, 1989), replaced by To the Extreme '
            "(SBK, 1990) with the same recordings. With The independent debut: Hooked; with The "
            "album that replaced it: To the Extreme. Ludacris's Incognegro and Back for the "
            "First Time are the same case."
        ),
        interactions=(
            "The demo-album rule (Act's own demo album) keeps deciding demo albums; Rule "
            "conflicts lists this rule beside the demo-album rule. " + _STAMP
        ),
        when_to_change="Choose The album that replaced it to tag such songs with the known album.",
        safety=_SAFE,
    ),
    "album_choice_reissue_soundtrack_song": SettingDetails(
        decides=(
            'Boyz II Men\'s "End of the Road", on the Boomerang soundtrack (1992) and on '
            "Cooleyhighharmony only from its 1993 reissue, two years after the first edition, goes "
            "to the soundtrack or that reissue. By default it stays on the soundtrack. It narrows "
            "the album-edition rule (Album edition after a soundtrack: the act's album edition "
            "after a soundtrack debut is the album), which keeps the album edition only when the "
            "act's own single of the song came out three months or more after the soundtrack, "
            "promoting the reissued album. In the contradictions audit a copy on such a reissue "
            "counts as a bonus edition, below the soundtrack. " + _RESEARCH
        ),
        options=(
            choice(
                "soundtrack",
                "The soundtrack · Recommended",
                "The soundtrack stays, marked \"the act's album added the soundtrack song only "
                'on a later reissue".',
            ),
            choice(
                "reissue_album",
                "The reissued album",
                "The album-edition rule decides: the album edition that added the song is the "
                "song's album, with its own date.",
            ),
        ),
        default=(
            "The soundtrack: the song first came out there, and an album reissue that added it a "
            "year or more later is not the song's original album."
        ),
        example=(
            'Boyz II Men "End of the Road": the Boomerang soundtrack (1992) and the 1993 reissue '
            "of Cooleyhighharmony (first released 1991). With The soundtrack: Boomerang. Steve "
            'Holy "Good Morning Beautiful" keeps Blue Moon (the album-edition rule): its single '
            "came six months after the Angel Eyes soundtrack."
        ),
        interactions=(
            "Narrows the album-edition rule (Album edition after a soundtrack); the "
            "VA-originals rule (Soundtrack or compilation original) and the bonus-track rule "
            "(Bonus-track album) stay. Rule conflicts lists this rule against the "
            "album-edition rule. " + _STAMP
        ),
        when_to_change="Choose The reissued album to give such songs the act's album.",
        safety=_SAFE,
    ),
    "album_choice_remaster_outtake_date": SettingDetails(
        decides=(
            'An alternate or unreleased take first issued on a remaster or deluxe edition, as "Day '
            "of the Eagle (outtake 2)\" on the 2007 Bridge of Sighs, gets the album's 1974 date or "
            "the edition's 2007. By default it takes that edition with the original album's title "
            "and date (as the later-main-edition rule, Song added on a later main edition, does "
            "for a later main edition), and no bonus-track mark for which the bonus-track rule "
            "(Bonus-track album) would demote it. " + _RESEARCH
        ),
        options=(
            choice(
                "original_album_date",
                "The original album's date · Recommended",
                "The album's own title and first date, marked \"outtake first released on the "
                "album's remaster\".",
            ),
            choice(
                "edition_date",
                "The edition's own date",
                "The edition-only rule's answer: the edition with its own date.",
            ),
        ),
        default=(
            "The original album's date: an outtake comes from the original album's sessions, so "
            "it is filed with that album and its date."
        ),
        example=(
            'Robin Trower "Day of the Eagle (outtake 2)", first on the 2007 remaster of Bridge '
            "of Sighs (1974): with The original album's date the file takes Bridge of Sighs, "
            "1974; with The edition's own date, 2007."
        ),
        interactions=(
            "Refines the edition-only rule (Song only on an edition) with the "
            "later-main-edition rule (Song added on a later main edition); the matching "
            "duplicate-quality evidence is Duplicate quality: remasters. " + _STAMP
        ),
        when_to_change="Choose The edition's own date to date outtakes by the remaster.",
        safety=_SAFE,
    ),
    "album_title_original_edition": SettingDetails(
        decides=(
            "The spelling of an album title from MusicBrainz. By default it is the title "
            "printed on the decided original edition: look-alike characters written as the "
            "real ones (a U+2236 ratio sign is a colon), a stylization in another script read "
            "through the readable release-group title, and a regional retitle of the same "
            "year that fewer editions carry following the original country's edition. The "
            "regional-title, retitled-reissue and library-twin title rules (Another region's "
            "title, Retitled reissue, Library twin's album title) keep the titles they "
            "decided. The contradictions audit spells an album by the same title. " + _RESEARCH
        ),
        options=(
            choice(
                "printed_original_edition",
                "The printed original edition · Recommended",
                'The title as printed on the original edition, marked "album title as printed '
                'on the decided original edition" when it changed.',
            ),
            choice(
                "chosen_release",
                "The chosen release's title",
                "The chosen release's own title, as that release spells it.",
            ),
        ),
        default=(
            "The printed original edition: the title printed on the original edition is the "
            "album's real name, free of look-alike characters, other scripts' stylizations and "
            "minor regional retitles."
        ),
        example=(
            'Ministry\'s "ΚΕΦΑΛΗΞΘ" is written "Psalm 69"; T\'Pau\'s US edition "T\'Pau" is '
            'written "Bridge of Spies", the UK original\'s title; "Your Hit Parade" with a U+2236 '
            "ratio sign for its colon is written with a colon."
        ),
        interactions=(
            "Refines Album title source set to The release's own title (inert under "
            "`release_group_title`); the retitled-reissue rule (Retitled reissue) keeps a "
            "retitled reissue's best-known title, the regional-title rule (Another region's "
            "title) a written regional title. " + _STAMP
        ),
        when_to_change=(
            "Choose The chosen release's title to write titles exactly as the chosen release "
            "spells them."
        ),
        safety=_SAFE,
    ),
    "album_choice_implausible_musicbrainz_date": SettingDetails(
        decides=(
            "Whether MusicBrainz's date wins a date disagreement (the date-source rule, "
            "Release date sources) also when it looks wrong. By default it wins only when it "
            "looks right. A promotional, bootleg or pseudo-release date, or a no-country or "
            'worldwide "YYYY-01-01" placeholder before every other edition, gives way at once '
            "to the album's earliest plausible edition; a lone edition a season or more "
            "before every other one gives way when a catalog contradicts it, to the next "
            "source of the date order (a year refined by the edition's date) or the earliest "
            "plausible edition. The contradictions audit sets promotional and placeholder "
            "dates aside too. " + _RESEARCH
        ),
        options=(
            choice(
                "best_reasonable",
                "The best reasonable date · Recommended",
                "An implausible MusicBrainz date gives way, marked \"MusicBrainz's date looks "
                'wrong".',
            ),
            choice(
                "musicbrainz",
                "MusicBrainz's date always",
                "MusicBrainz's earliest date wins every disagreement.",
            ),
        ),
        default=(
            "The best reasonable date: a promotional, placeholder or lone outlying date is a "
            "catalog artefact, not the album's release date."
        ),
        example=(
            "Kelly Clarkson's Breakaway: MusicBrainz's lone \"2003\" edition against the "
            "2004-11-30 release every other edition and Wikipedia's data carry: 2004-11-30. "
            "Jennifer Lopez's This Is Me... Then: a no-country 2001-01-01 entry before the "
            "2002-11-19 US release: 2002."
        ),
        interactions=(
            "Refines the date-source rule (Release date sources); the precise-date rule "
            "(Fuller date no source contradicts) still keeps a fuller date. Rule conflicts "
            "lists this rule against the date-source rule. " + _STAMP
        ),
        when_to_change=(
            "Choose MusicBrainz's date always to keep the date-source rule without exceptions."
        ),
        safety=_SAFE,
    ),
    "album_choice_same_month_composer_soundtrack": SettingDetails(
        decides=(
            "Blondie's \"Call Me\", out in February 1980 as a single and on Giorgio Moroder's "
            "American Gigolo soundtrack with no day to order them, can take the single, the "
            "soundtrack under Moroder, or wait for Review. By default it takes the single. It "
            "narrows the unordered single-and-soundtrack rule (Single and soundtrack the day "
            "cannot order: a single and a soundtrack the day cannot order go to the "
            "soundtrack). " + _RESEARCH
        ),
        options=(
            choice(
                "single",
                "The single · Recommended",
                "The single leads, marked \"the act's single came out the same month as its "
                'composer-credited soundtrack"; the soundtrack is not proposed first.',
            ),
            choice(
                "soundtrack",
                "The soundtrack",
                "The unordered single-and-soundtrack rule decides: the soundtrack, album "
                "artist its composer (the one-composer soundtrack rule, Film soundtrack by "
                "one composer).",
            ),
            choice(
                "review",
                "Review",
                "Both wait for Review (the single and soundtrack order unproven).",
            ),
        ),
        default=(
            "The single: it is the act's own release of the song, while the composer-credited "
            "soundtrack of the same month would file the song under the composer."
        ),
        example=(
            'Blondie "Call Me": the single and Giorgio Moroder\'s American Gigolo soundtrack '
            "both came out in February 1980. With The single: the single; with The soundtrack: "
            "American Gigolo, album artist Giorgio Moroder."
        ),
        interactions=(
            "Narrows the unordered single-and-soundtrack rule (Single and soundtrack the day "
            "cannot order); needs the lead-single rule (Lead single before its soundtrack set "
            "to The artist's single), inert otherwise. " + _STAMP
        ),
        when_to_change="Choose The soundtrack or Review to decide such months another way.",
        safety=_SAFE,
    ),
    "album_artist_various_on_artist_album": SettingDetails(
        decides=(
            "The album artist a candidate approval writes when its release is the act's own "
            "album, EP or single (MusicBrainz types it so, credited to the act, no compilation "
            "or soundtrack type) and the album artist would stay the compilation rip's raw "
            '"Various Artists". The written album must be that release. A reviewer\'s own '
            "values are written as they stand."
        ),
        options=(
            choice(
                "release_credit",
                "The release's credit · Recommended",
                "The release's own credit is the album artist (else the written artist's act), "
                "then spelled by the usual rules (plain name, the name authority).",
            ),
            choice(
                "keep_current",
                "Keep the file's album artist",
                'The file\'s "Various Artists" stays when the approval keeps the album.',
            ),
        ),
        default=(
            "The release's credit: an artist album left under Various Artists is filed apart "
            "from the act's other albums in Plex."
        ),
        example=(
            "Louisiana Red's Hot Sauce (1987), Gene Autry's Western Classics and Big Hits by "
            'Prado kept "Various Artists" from compilation rips; with The release\'s credit they '
            'are written "Louisiana Red", "Gene Autry" and "Pérez Prado".'
        ),
        interactions=(
            "Runs after the Various Artists release rule "
            "(`candidate_is_various_artists_release`) and the joint-album rule (Joint album's "
            "album artist); the accompaniment-credit rule (Orchestra in the album artist) "
            "spells the result."
        ),
        when_to_change="Choose Keep the file's album artist to leave such files as they were.",
        safety=(
            "A write still goes through the preview, the Apply path's backup and Undo; only the "
            "album artist of an approval of the act's own release changes."
        ),
    ),
    "approved_contradictions_evidence": SettingDetails(
        decides=(
            "What the approved-contradictions audit knows about a copy's album. Release "
            "facts: MusicBrainz's facts research stored for the copy's release (else another "
            "applied candidate of the same album): the release group's primary and secondary "
            "types and credit decide the role (a compilation tagged with the act is a "
            "compilation; a Various Artists soundtrack tagged with the act is Various "
            "Artists; an album titled as the song is an album; a track a later edition added "
            "is a bonus edition), the release group's first plausible date orders the albums "
            "(promotional and placeholder dates set aside), dates are never cut to a year, "
            "and album titles take the printed original edition's title (Album title from the "
            "original edition), never the Library's majority. " + _AUDIT
        ),
        options=(
            choice(
                "release_facts",
                "MusicBrainz release facts · Recommended",
                "Roles, years, dates and titles from the stored release facts; the tags only "
                "where none are stored.",
            ),
            choice(
                "tags",
                "The tags",
                "Roles and dates from the tags and titles from the release titles with the "
                "Library's majority as tie-break.",
            ),
        ),
        default=(
            "MusicBrainz release facts: tags often carry a compilation's role or date, so audit "
            "items whose roles and dates come from the tags are often wrong."
        ),
        example=(
            'Frankie Goes to Hollywood "Relax": a copy on Maximum Joy (tagged with the act, '
            'MusicBrainz typed Compilation) does not decide; Van Halen\'s "1984" is not moved '
            "to 1983 by a misdated worldwide entry; Al Green's Let's Stay Together album copy "
            "loses the single's date."
        ),
        interactions=(
            "Works with Contradiction audit spellings and Contradiction audit Various Artists "
            "copies; Album title from the original edition names the title."
        ),
        when_to_change=(
            "Choose The tags only to compare with an audit that reads roles and dates from the "
            "tags."
        ),
        safety=_AUDIT_SAFE,
    ),
    "approved_contradictions_identity": SettingDetails(
        decides=(
            "Which approved copies the audit counts as one recording. Copies linked only by a "
            "merged MusicBrainz recording id or a chain through a third copy can be clearly "
            "different recordings, or doubtful ones. Aligned pairs: every copy is compared with "
            "the deciding copy directly by an aligned fingerprint (bit error 0.15 or less, the "
            "inventory print, else the file's current or latest identification run's); a copy "
            "clearly another recording (above 0.25) is no contradiction, a doubtful one is "
            "listed for review without a proposal (`recording_unconfirmed`). " + _AUDIT
        ),
        options=(
            choice(
                "aligned_pair",
                "A direct fingerprint match · Recommended",
                "Each proposal needs a direct aligned match with its deciding copy (or the "
                "tape-rip pairing of Longer tape rips).",
            ),
            choice(
                "linked",
                "Any recording id or fingerprint link",
                "Copies linked by a shared recording id or a chain of fingerprint matches count "
                "as one recording.",
            ),
        ),
        default=(
            "A direct fingerprint match: a shared recording id or a chain through a third copy "
            "can link different recordings, while a direct match proves the pair."
        ),
        example=(
            'Crosby, Stills & Nash "Woodstock": the 9:02 live take matched a compilation copy '
            "that matched the 7:28 album take; with A direct fingerprint match the live take is "
            "never proposed onto Déjà Vu."
        ),
        interactions=(
            "The tape-rip rule (Longer tape rips) pairs a longer tape rip; the alignment "
            "window is Fingerprint alignment window."
        ),
        when_to_change=(
            "Choose Any recording id or fingerprint link only to compare with an audit that "
            "counts such links."
        ),
        safety=_AUDIT_SAFE,
    ),
    "approved_copy_album_rips": SettingDetails(
        decides=(
            "What the contradictions audit does with an approved copy inside a complete album "
            "rip (five or more files and at least half of its folder share its album and album "
            "artist). By default, like Retain full albums, such copies are left intact: listed "
            "for review (`album_rip`), never proposed. " + _AUDIT
        ),
        options=(
            choice(
                "leave_intact",
                "Leave them intact · Recommended",
                "The item is marked `album_rip`, its proposal withdrawn.",
            ),
            choice(
                "rewrite",
                "Rewrite them like other copies",
                "The item keeps its proposal, marked `album_rip`.",
            ),
        ),
        default=(
            "Leave them intact: a complete album rip is a whole album, and moving one of its "
            "tracks to another album would break it, as Retain full albums keeps whole albums "
            "together."
        ),
        example=(
            'Sammy Hagar "Heavy Metal" inside the complete Heavy Metal soundtrack rip stays there '
            "although his own album Standing Hampton was decided later."
        ),
        interactions=(
            "Narrows the approved-copy contradictions rule (Approved copies a later decision "
            "contradicts); Duplicate copies: retain full albums keeps whole albums in the "
            "duplicates audit the same way."
        ),
        when_to_change="Choose Rewrite them to move such copies with the others.",
        safety=_AUDIT_SAFE,
    ),
    "approved_longer_copy_no_fingerprint": SettingDetails(
        decides=(
            "Whether an approved copy 4-6 seconds longer than its deciding copy whose fingerprint "
            "matches no copy counts as the same recording. Such copies are usually radio or tape "
            "rips started and stopped by hand; by default, approved, they are writeable, "
            "especially when the song has no other recording. The audit first compares them by "
            "a lead-in, lead-out and tape-speed tolerant segmented alignment (10-second windows "
            "each aligned on its own, median bit error 0.20 or less: `tape_rip_fingerprint`); "
            "without that match a lone copy of the song's only recording pairs by its length "
            "(`tape_rip_length`). " + _AUDIT
        ),
        options=(
            choice(
                "writeable",
                "Writeable · Recommended",
                "The copy is proposed with the others (basis `tape_rip_length`).",
            ),
            choice(
                "hold",
                "Hold for review",
                "The copy is listed for review without a proposal (`longer_copy_unconfirmed`).",
            ),
        ),
        default=(
            "Writeable: a few extra seconds at the start or end are the mark of a hand-started "
            "rip rather than another recording, and the copy was approved."
        ),
        example=(
            'Procol Harum "A Whiter Shade of Pale" taped from the radio, 5 s longer than the LP '
            "copy, no fingerprint match: with Writeable it is proposed onto the LP."
        ),
        interactions=(
            "Relaxes Contradiction audit recordings set to A direct fingerprint match for "
            "such copies; a segmented fingerprint match pairs them under either value."
        ),
        when_to_change="Choose Hold for review to listen before such copies are rewritten.",
        safety=_AUDIT_SAFE,
    ),
    "approved_regional_twins": SettingDetails(
        decides=(
            "In the contradictions audit, a recording's approved copies on two titles of one "
            "release group, or on the act's albums from two countries a year apart, stay or are "
            "proposed onto the original edition. By default, if the editions differ, both are "
            "kept; otherwise the copies follow the original edition. Editions differ when they "
            "are two release groups or their cached tracklists differ; without a cached tracklist "
            "both are kept. " + _AUDIT
        ),
        options=(
            choice(
                "differing_editions_kept",
                "Keep differing editions · Recommended",
                "Differing editions keep their titles (`regional_twins_kept`); the same edition "
                "under another title follows the original edition's title.",
            ),
            choice(
                "keep_written",
                "Keep every written title",
                "Every approved twin keeps its written title.",
            ),
            choice(
                "original_edition",
                "Follow the original edition",
                "Every approved twin is proposed onto the original edition.",
            ),
        ),
        default=(
            "Keep differing editions: two editions with different contents are two albums, "
            "while one edition under two titles is one album that carries the original title."
        ),
        example=(
            "Focus: Moving Waves and Focus II with one tracklist follow Moving Waves; Soul II "
            "Soul's Club Classics Vol. One (UK) and Keep On Movin' (US), two release groups, are "
            "both kept."
        ),
        interactions=(
            "Beside the regional-title rule (Another region's title) for research; the "
            "original-edition title rule (Album title from the original edition) names the "
            "original edition's title."
        ),
        when_to_change=(
            "Choose Follow the original edition to unify regional twins, or Keep every written "
            "title to leave them all."
        ),
        safety=_AUDIT_SAFE,
    ),
    "duplicate_copies_quality_remaster": SettingDetails(
        decides=(
            "Whether a remaster is quality evidence when duplicate copies are ranked. By "
            "default a copy whose title or album names a remaster wins when the measured "
            "quality factors tie, before the location priority, in both quality models; and a "
            "remaster label alone does not keep two copies apart. the duplicate comparison "
            "and its removal read it."
        ),
        options=(
            choice(
                "after_measured",
                "A remaster wins a measured tie · Recommended",
                "After the measured factors, a remaster before the location; a removed copy "
                "names the remaster as the deciding criterion.",
            ),
            choice(
                "off",
                "No evidence",
                "A remaster is no evidence and a remaster label keeps copies apart.",
            ),
        ),
        default=(
            "A remaster wins a measured tie: remasters typically have better audio, so when the "
            "measurements cannot separate two copies the remaster is kept."
        ),
        example=(
            '"Dreams" from Rumours and from Rumours (Remastered) at the same bit rate and '
            "integrity: the remaster is kept, even under the lower location priority."
        ),
        interactions=(
            "After Duplicate quality: factors (or the basic order Duplicate copies: audio "
            "quality), before Duplicate copies: keep first under."
        ),
        when_to_change="Choose No evidence to rank remasters like any other copy.",
        safety=(
            "Duplicate removal stays a confirmed preview and execute that moves copies to "
            "the recovery folder (never a permanent delete), with playlist entries carried."
        ),
    ),
}

__all__ = ["DETAILS"]
