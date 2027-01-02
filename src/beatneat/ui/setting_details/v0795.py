"""Explanations of the rules for an edition that carries another recording, an act's release
billing, radio edits as recordings, joint albums, compilation frames on an album write and
tie-in representative covers; of the rule-conflict detector; and of the bundled SQLite.

The naming rules are Settings > Naming rows, the tie-in rule a Settings > Artwork row of the
representative covers, the rule-conflict rows sit below the naming rows, and the SQLite rows are
Settings > Appearance & diagnostics rows below the update checks. The identity-risk rule needs
no setting of its own: the identity check (``identity_fingerprint_conflict``) already holds those
files (docs/album-choice-rules.md).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

_RESEARCH = (
    "Deep Research reads it when it orders a recording's releases (Process To Approval, Deep "
    "Research, Process To Approval); the proposals it makes are what Review shows and what "
    "Full Auto works from. Every interface reads the same saved setting."
)
_STAMP = (
    "A value other than the default adds an album-choice segment to the research stamp, so after "
    "a change the next processing pass researches every track whose research is not settled "
    "under the new value. A saved research run from before these rules is researched again when "
    "its lead is an edition another rule names or a collection the radio-edit collection rule "
    "took for a radio edit; a joint album's credit is read from the stored release at write time."
)
_SAFE = (
    "The rule only orders and labels research proposals: a proposal is written after a "
    "reviewer's approval or a proven Full Auto route, through the preview, a verified backup and "
    "Undo. A reviewer's own approval is always written as it stands."
)

DETAILS: dict[str, SettingDetails] = {
    "album_choice_edition_recording": SettingDetails(
        decides=(
            "What happens when the edition another rule names (the foreign edition of Song "
            "only on a foreign edition, the special edition with its bonus disc of B-side "
            "first on a bonus disc) carries another recording of the song than the file: a "
            "re-recording, a remix, another take. By default the recording rule (Longer take) "
            "beats an edition another rule names, so the file takes its own recording's first "
            "release (its single, its album). The edition's track must name the file's "
            "recording (the fingerprint's MusicBrainz recording, else an opened recording of "
            "the file's length); otherwise the edition rule steps back and research records "
            "the rule conflict. " + _RESEARCH
        ),
        options=(
            choice(
                "recording_first_release",
                "The recording's own first release · Recommended",
                "An edition carrying another recording is not taken; the file recording's "
                "earliest official release leads (a B-side single included), marked as an edition "
                "that carries another recording, with `rule_conflict` evidence naming the edition "
                "rule (Song only on a foreign edition or B-side first on a bonus disc), the "
                "recording rule (Longer take) and the winner.",
            ),
            choice(
                "ruled_edition",
                "The ruled edition whatever it carries",
                "The edition the other rule names is taken even when its track is another "
                "recording.",
            ),
        ),
        default=(
            "The recording's own first release: an edition counts for a song only when it "
            "carries the file's recording, as for Jet's \"Hey Kids\"."
        ),
        example=(
            "Jet's \"Hey Kids\": the foreign-edition rule names Shine On's US edition, but that "
            "edition carries the 2006 re-recording while the file is the 2003 original, first "
            'released as a B-side of the UK "Are You Gonna Be My Girl" single. With The '
            "recording's own first release the file takes that single; with The ruled edition it "
            "takes Shine On."
        ),
        interactions=(
            "Applies to the foreign-edition rule (Song only on a foreign edition) and the "
            "bonus-disc B-side rule (B-side first on a bonus disc); the recording rule itself "
            "is the longer-take rule (Longer take). Settings > Albums and releases > Rule "
            "conflicts and the settings conflict check list the pair with its winner. " + _STAMP
        ),
        when_to_change=(
            "Choose The ruled edition only to take the edition another rule names even when it "
            "carries another recording."
        ),
        safety=_SAFE,
    ),
    "artist_name_release_billing": SettingDetails(
        decides=(
            'Tracks of Nilsson Schmilsson, credited "Nilsson" while Plex\'s agent matched '
            '"Harry Nilsson", either keep the shorter credit, with no spelling split reported, '
            "or are written as Harry Nilsson. By default the tags follow the act's own billing on "
            'the release, as the preferred spelling 98° does, which narrows "artist spelling = '
            'the Plex name" to releases whose credit names the act in no other billing form. A '
            "billing form is the act's surname (Nilsson) or, when the release credits that act so "
            "(a MusicBrainz credit or alias of the same artist), its first name (Janet). "
            "Approvals, the approved-contradictions and spelling-splits audits, the Plex check "
            "and Plex sync all follow it."
        ),
        options=(
            choice(
                "release_credit",
                "The release's own billing · Recommended",
                "The credit stays as the release bills the act; no conversion to the Plex name, "
                "no spelling split reported for it, and Plex's grouping under its artist is left "
                "as it is.",
            ),
            choice(
                "plex_name",
                "The Plex artist's name",
                "The Plex artist's name replaces the release's billing (Harry Nilsson for Nilsson "
                "Schmilsson).",
            ),
        ),
        default=(
            "The release's own billing: the tags carry the name the release prints, as a "
            "preferred spelling such as 98° does."
        ),
        example=(
            'Nilsson Schmilsson (1971) credits "Nilsson"; Plex\'s agent matched the artist as '
            '"Harry Nilsson". With The release\'s own billing the tracks keep "Nilsson" and '
            'neither audit proposes "Harry Nilsson"; with The Plex artist\'s name they are '
            "written as Harry Nilsson."
        ),
        interactions=(
            "A preferred spelling (Band's preferred spellings) that names a billing form wins "
            "over this rule; the Plex name (Artist name spelling) applies to every other "
            "credit. Rule conflicts lists both pairs."
        ),
        when_to_change=(
            "Choose The Plex artist's name to spell every act exactly as Plex names its artist, "
            "even where the release billed it shorter."
        ),
        safety=(
            "Spelling only: a write still goes through the preview, the Apply path's backup and "
            "Undo, and the audits are read-only until their own confirmed rewrite."
        ),
    ),
    "rule_conflict_updates": SettingDetails(
        decides=(
            "What a settings change does when it leaves rules without a winner. The detector "
            "identifies conflicting rules so the logic cannot be configured into a conflict. "
            "Every rule has a precedence (docs/album-choice-rules.md, Rule precedence), so "
            "two rules that can disagree on a track are decided by it; a configuration the "
            "precedence cannot decide (a preferred-spelling cycle such as 98 Degrees = 98°; "
            "98° = 98 Degrees, a chain, one variant with two preferred spellings) is "
            "unresolvable. changing Settings, the desktop's Save and a profile import check "
            "the change."
        ),
        options=(
            choice(
                "refuse_unresolvable",
                "Refuse rules without a winner · Recommended",
                "A change that introduces an unresolvable conflict is not saved and says why; "
                "conflicts the precedence decides are saved and listed.",
            ),
            choice(
                "warn_only",
                "Save and list them",
                "Every change is saved; the unresolvable conflicts are listed with it and in "
                "Rule conflicts, and the first preferred spelling named wins.",
            ),
        ),
        default=(
            "Refuse rules without a winner, so the logic cannot be configured into a conflict "
            "the precedence cannot decide."
        ),
        example=(
            'Saving the preferred spellings "98 Degrees = 98°; 98° = 98 Degrees" is refused: '
            "each spelling sends the other back, so no rule says which one the tags carry. "
            'Saving "Nilsson = Harry Nilsson" is accepted: the preferred-spelling rule '
            "(Band's preferred spellings) wins over the release-billing rule (Act billed "
            "shorter than Plex) by precedence, and the change lists that pair."
        ),
        interactions=(
            "the settings conflict check (HTTP POST /v1/settings/conflicts, MCP "
            "settings_conflicts, the terminal's automation call) shows the precedence and "
            "every conflict, with `changes` for settings not yet saved; Settings > Albums and "
            "releases > Rule conflicts shows them."
        ),
        when_to_change=(
            "Choose Save and list them only to stage several related changes, then fix what the "
            "list names."
        ),
        safety=(
            "Read-only detection; a refused change saves nothing and changes no file. Stored "
            "settings are never rewritten by the check."
        ),
    ),
    "rule_conflict_evidence": SettingDetails(
        decides=(
            "Whether a decision two rules disagreed on records it. When two rules disagree on "
            "one track (the recording rule Longer take against the foreign edition of Song "
            "only on a foreign edition, Single and VA compilation, unorderable against Single "
            "and soundtrack the day cannot order, Hits collection's bonus disc against the "
            "review of Song only on an edition, Title song on a composer's soundtrack against "
            "Film soundtrack by one composer, Act billed shorter than Plex against the Plex "
            "name, Band's preferred spellings against Orchestra in the album artist), "
            "research and the spelling audits follow the rule precedence and add "
            "`rule_conflict` evidence naming both rules and the winner; Review lists it with "
            "the proposal's evidence, naming each rule by its Settings label, and the audits' "
            "items carry it."
        ),
        options=(
            choice(
                "record",
                "Record the conflict · Recommended",
                "`rule_conflict` evidence (weight 0: it changes no score) and the "
                'informational mark "two rules disagreed; the precedence decided".',
            ),
            choice(
                "off",
                "Follow the precedence silently",
                "The same decisions, without the evidence or the mark.",
            ),
        ),
        default=(
            "Record the conflict, so Review and the research outcome say which rules disagreed "
            "and which one won."
        ),
        example=(
            'Jet\'s "Hey Kids": the proposal of the UK single carries the evidence "Rules Song '
            "only on a foreign edition, Longer take and Ruled edition with another recording "
            "disagreed; Ruled edition with another recording won by precedence: Shine On's US "
            'edition carries another recording than the file", and Review shows it beside the '
            "single."
        ),
        interactions=(
            "The decisions follow the precedence either way; only the evidence depends on "
            "this setting. the settings conflict check lists the pairs the current settings "
            "allow."
        ),
        when_to_change=(
            "Choose Follow the precedence silently to keep Review's evidence lists short."
        ),
        safety="Evidence only: it changes no proposal, no score and no file in the library.",
    ),
    "sqlite_library": SettingDetails(
        decides=(
            "Which SQLite library every database connection of BeatNeat uses. The bundled "
            "library keeps SQLite current as new versions come out: it is the pysqlite3 package, "
            "the standard library's sqlite3 module built with a current SQLite (pysqlite3 0.6.2 "
            "carries SQLite 3.54.1); Python's own is CPython's sqlite3 (3.49.1 in Python "
            "3.12.10). The choice is read once at start, before the first connection, from "
            "sqlite-library.json beside the database, so a change applies after a restart."
        ),
        options=(
            choice(
                "bundled",
                "Bundled current SQLite · Recommended",
                "pysqlite3, kept current by SQLite updates; if it cannot be imported or fails its "
                "self-test (version, JSON1, a WAL database, deterministic functions, backup, "
                "read-only URIs), the process falls back to Python's own and says why.",
            ),
            choice(
                "python",
                "Python's own SQLite",
                "CPython's sqlite3, the library of the Python interpreter that runs BeatNeat.",
            ),
        ),
        default=(
            "Bundled current SQLite, with Python's own as the automatic fallback when the "
            "bundled library fails its self-test."
        ),
        example=(
            "On a Windows computer with Python 3.12.10, Bundled current SQLite runs SQLite "
            "3.54.1 and System status names it; switching to Python's own and restarting runs "
            "3.49.1 on the same database file, which needs no migration either way."
        ),
        interactions=(
            "SQLite updates keep the bundled library current. The environment variable "
            "BEATNEAT_SQLITE_LIBRARY overrides this setting for one process (tests, CI)."
        ),
        when_to_change=(
            "Choose Python's own SQLite only when the bundled library misbehaves on this "
            "computer; restart BeatNeat and the background server afterwards."
        ),
        safety=(
            "One library per process, chosen before the first connection, so two copies of "
            "SQLite never share the database file inside one process; SQLite's file and WAL "
            "formats are the same for both, proven both ways by the tests."
        ),
    ),
    "sqlite_auto_update": SettingDetails(
        decides=(
            "Whether BeatNeat checks SQLite's releases and updates the bundled SQLite for "
            "the user, like the check for new versions of BeatNeat. The checks read "
            "sqlite.org's download page and PyPI's pysqlite3 index, paced by Update checks "
            "with the update check's backoff; the state is sqlite-update-state.json in the "
            "data folder."
        ),
        options=(
            choice(
                "automatic",
                "Check and update automatically · Recommended",
                "A newer pysqlite3 wheel for this computer is downloaded from "
                "files.pythonhosted.org, its size and SHA-256 checked against PyPI, installed "
                "beside the database, self-tested in a separate Python and used from the next "
                "start; only while no write runs, rolled back when it fails.",
            ),
            choice(
                "notify",
                "Check and notify only",
                "The check runs and the notice names the newer SQLite; nothing is installed.",
            ),
            choice("off", "Never check", "No SQLite check runs and no notice is shown."),
        ),
        default=(
            "Check and update automatically: a source or uv installation installs a verified "
            "newer bundled SQLite for the next start."
        ),
        example=(
            "When pysqlite3 0.6.2 (a newer SQLite) appears, the next daily check stages it while "
            "no write runs, the notice says SQLite update ready, and the next start of the "
            "desktop or the background server runs it; an installer build only announces it."
        ),
        interactions=(
            "Paced by Update checks (Only when I check runs it only from Check now "
            "in the SQLite row, "
            "Check for SQLite updates or `beatneat update-check --sqlite`). The library "
            "itself is SQLite library."
        ),
        when_to_change=(
            "Choose Check and notify only to approve SQLite updates yourself, or Never check on "
            "a computer without internet access."
        ),
        safety=(
            "Never during a write: staging waits while one runs, the running library is never "
            "replaced in place, and a copy that fails its self-test, or never confirms its first "
            "start, is withdrawn and the previous library used (docs/data-safety.md)."
        ),
    ),
    "album_choice_radio_edit_recording": SettingDetails(
        decides=(
            "Whether a radio edit counts as a recording of its own when the radio-edit "
            "collection rule (Radio edit of a collection's later track) would move it to the "
            "act's collection. By default a radio edit is a different recording under the "
            "edition-recording rule (Ruled edition with another recording), so the radio-edit "
            "collection rule takes the collection only when the collection's edition carries "
            "the same edit (the fingerprint names its recording, or its length fits the "
            "file's); otherwise the edit keeps its own first release, the single research "
            "leads with. " + _RESEARCH
        ),
        options=(
            choice(
                "edit_first_release",
                "The edit's own first release · Recommended",
                "The collection is taken for a radio edit only when it carries that same edit; a "
                "collection with the album take leaves the single leading, with `rule_conflict` "
                "evidence naming the rules (Radio edit of a collection's later track, Radio edit "
                "on a collection and Ruled edition with another recording) and the winner (Radio "
                "edit on a collection).",
            ),
            choice(
                "collection_any_take",
                "A collection with any take of the song",
                "The radio-edit collection rule takes the act's collection whatever take of the "
                "song it carries.",
            ),
        ),
        default=(
            "The edit's own first release: a radio edit is a recording of its own, so a "
            "collection counts for it only when the collection carries that edit."
        ),
        example=(
            "A 3:50 radio edit of a 5:10 album track that a later edition of the act's hits "
            "collection added: when the collection carries the 5:10 album take, the edit keeps "
            "its single; Baz Luhrmann's \"Everybody's Free (To Wear Sunscreen)\" still goes to "
            "Something for Everybody because that collection carries the same edit."
        ),
        interactions=(
            "Narrows the radio-edit collection rule (Radio edit of a collection's later "
            "track); the recording rule is the edition-recording rule (Ruled edition with "
            "another recording) over the longer-take rule (Longer take). Settings > Albums "
            "and releases > Rule conflicts and the settings conflict check list the "
            "radio-edit collection rule against this rule and the edition-recording rule, "
            "with its winner. " + _STAMP
        ),
        when_to_change=(
            "Choose A collection with any take only to let the radio-edit collection rule move "
            "every radio edit to the collection."
        ),
        safety=_SAFE,
    ),
    "album_artist_joint_album": SettingDetails(
        decides=(
            '"Dream a Little Dream of Me" from Ella and Louis Again gets album artist "Ella '
            'Fitzgerald & Louis Armstrong" or just "Ella Fitzgerald", so Plex files it under '
            "the pair or the first act. By default the album artist is the whole joint credit, as "
            "the release credits it; no 'with' cut, no plain name of one act, no Library "
            "convergence onto one act. " + _RESEARCH
        ),
        options=(
            choice(
                "joint_credit",
                "The whole joint credit · Recommended",
                "An album (MusicBrainz type Album, neither soundtrack nor compilation, not "
                "Various Artists) whose release credits two or more acts takes that whole credit "
                "as album artist, marked as a joint album in research; writes and the desktop "
                "keep it whole.",
            ),
            choice(
                "track_act",
                "The track's own act",
                "The album artist follows the track's own act, usually the first act of the "
                "credit.",
            ),
        ),
        default=(
            "The whole joint credit: a joint album belongs to all its acts, as its release "
            "credits them."
        ),
        example=(
            '"Dream a Little Dream of Me" from Ella Fitzgerald and Louis Armstrong\'s Ella and '
            'Louis Again: the album artist is "Ella Fitzgerald & Louis Armstrong", not "Ella '
            'Fitzgerald"; Queen & David Bowie\'s "Under Pressure" on Queen\'s Hot Space keeps '
            "Queen (Album artist of a joint track credit: the album is Queen's alone)."
        ),
        interactions=(
            "Comes after the joint-track credit rule (Album artist of a joint track credit: a "
            "joint track on one act's album) and before the accompaniment-credit rule "
            "(Orchestra in the album artist, which would cut a 'with' credit) and the "
            "Library's album spelling; the Full Auto related-act hold does not hold a joint "
            "credit. Settings > Albums and releases > Rule conflicts lists this rule over the "
            "accompaniment-credit rule. " + _STAMP
        ),
        when_to_change=(
            "Choose The track's own act if Plex should file joint albums under the first act only."
        ),
        safety=_SAFE,
    ),
    "album_write_original_frames": SettingDetails(
        decides=(
            "What an album write does with the frames a compilation rip leaves behind. By "
            "default, when an album is written, the original-date frames the file has (ID3 TDOR, "
            "TORY, originalyear; MP4 and Vorbis ORIGINALDATE / ORIGINALYEAR) take the album's "
            'date, and the compilation flag (TCMP, cpil, COMPILATION) and a "Various Artists" '
            "album-artist sort (TSO2, soaa, ALBUMARTISTSORT) are removed, except for a Various "
            "Artists album. Plex splits an album when these disagree among its tracks."
        ),
        options=(
            choice(
                "align",
                "Align with the album · Recommended",
                "An Apply or Full Auto write that sets the album aligns exactly these frames "
                "(none is added, a real sort name stays); the preview and receipt list the "
                "frames before the write (`album_frames`).",
            ),
            choice(
                "preserve",
                "Preserve them byte for byte",
                "Such frames stay as the rip left them, like every other tag the write does not "
                "manage.",
            ),
        ),
        default=(
            "Align with the album: Plex splits an album whose tracks disagree in these frames, "
            "so aligning them keeps the album's tracks together."
        ),
        example=(
            "Santana's Abraxas can show 1990 in Plex: tracks ripped from a 1990 compilation "
            'keep TDOR 1990, TCMP 1 and TSO2 "Various Artists" after an album write gives them '
            "Abraxas. With Align the next album write sets TDOR to 1970, removes TCMP and TSO2, "
            "and Plex shows one Abraxas of 1970."
        ),
        interactions=(
            "Writes only: Apply, Full Auto and the batch writes read it; research is "
            "unchanged. stale frames check lists files written earlier that still carry such "
            "frames, for a follow-up rewrite. A Various Artists original keeps them (this "
            "rule's exception; Soundtrack or compilation original decides which albums are)."
        ),
        when_to_change=(
            "Choose Preserve only if another tool maintains these frames on purpose and must "
            "find them untouched."
        ),
        safety=(
            "The tag-preservation check lets exactly these frames change, only on an album "
            "write; the receipt and the journal before-state keep their earlier values, the "
            "verified recovery backup restores every byte on Undo, and the staged copy is "
            "verified before it replaces the file (docs/data-safety.md)."
        ),
    ),
    "representative_cover_tie_in": SettingDetails(
        decides=(
            "Which representative cover is offered first when the act's own nearest album or "
            "single is a film or TV tie-in, whose cover shows the film's image or another "
            "person. By default a tie-in or another person is avoided first; otherwise the act's "
            "own cover is used. A tie-in is a soundtrack title, MusicBrainz's Soundtrack type, a "
            "title naming the film or show a soundtrack of the song is from, or the same picture "
            "at another source."
        ),
        options=(
            choice(
                "avoid_tie_in",
                "After the act's other images · Recommended",
                "Tie-in covers rank after every other own cover, photo of the act and keyword "
                "image, still before a generated text cover; each candidate names why it is a "
                "tie-in (`tie_in`).",
            ),
            choice(
                "nearest_first",
                "Nearest in time first",
                "The act's album or single nearest in time first; tie-ins are only labelled.",
            ),
        ),
        default=(
            "After the act's other images: a tie-in cover shows the film or another person "
            "rather than the act, as for Full Blown Rose's Tru Calling single."
        ),
        example=(
            "Full Blown Rose's \"Demos 2004\" has no cover anywhere; the act's nearest release "
            "is the \"Tru Calling\" single, whose cover is the TV show's. With After the act's "
            "other images the act's own album cover is offered first and Tru Calling last before "
            "the generated cover."
        ),
        interactions=(
            "Orders the representative covers of Representative covers: kinds (Find a "
            "Representative Image, Find a Representative Image); Full Auto embeds one only as "
            "Representative covers in Full Auto allows."
        ),
        when_to_change=(
            "Choose Nearest in time first to let the nearest release lead whatever its cover shows."
        ),
        safety=(
            "Ranking only: a representative cover is embedded after a reviewer picks or pins it "
            "(or as Full Auto's setting allows), through the artwork preview, a backup and Undo."
        ),
    ),
}
