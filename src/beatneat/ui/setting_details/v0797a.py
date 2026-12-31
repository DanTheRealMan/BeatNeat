"""Explanations of the write-path and accuracy settings.

Settings > Naming: reviewer values, album-artist convergence (scope and spelling), repeated titles,
display-only spellings, film premiere dates and stereo re-recordings. Settings > Fingerprinting:
the fingerprint decode fallback and the windowed fingerprint comparison. Settings > Integrations:
the tranche source checks, damaged sources in the receipt, taken file names and two approvals
seconds apart. Settings > Safety: frames-only write backups. Rows: ``ui/v0797a_settings.py``.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_WRITE_SAFE = (
    "Every write still goes through the Apply preview, a verified backup, a staged copy, the "
    "write rehearsal, verification and the journal; nothing is ever deleted."
)
_RESEARCH_SAFE = (
    "The rule only orders, dates, marks or holds research proposals: a proposal is written after "
    "a reviewer's approval or a proven Full Auto route, through the preview, a verified backup "
    "and Undo. A reviewer's own approval is always written as it stands."
)
_TRANCHE = (
    "Running a reviewed tranche reads it (desktop, HTTP, MCP and the terminal run the same "
    "job); the receipt reports what it did."
)

DETAILS: dict[str, SettingDetails] = {
    "manual_value_convergence": SettingDetails(
        decides=(
            "Whether a reviewer's own values (Approve with my values, a reviewer values "
            "decision, a tranche values or `frames_only` row) are written exactly as given, "
            "or converge like a research value to the Library's spelling, the album's other "
            "copies and the release billing. Converging can replace a reviewer's deliberate "
            'spelling: a reviewer\'s "Chicago" becomes "Chicago Transit Authority" under the '
            "release-billing rule (Act billed shorter than Plex)."
        ),
        options=(
            choice(
                "write_as_given",
                "Write them as given · Recommended",
                "The reviewer's album artist is written as given whether the approval keeps the "
                "album or not; no credit spelling, plain name or album convergence replaces it "
                "(the look-alike repair every approval applies to its text stays).",
            ),
            choice(
                "record_substitution",
                "Converge them and record the substitution",
                "The value converges like a research value; the Full Auto item and the Apply "
                "preview record `value_substituted` (the given and written value and the rule), "
                "and the item asks for attention (`reviewer_values_not_written`).",
            ),
        ),
        default=(
            "Write them as given: a reviewer's explicit album artist is a decision, so it is "
            "written even when the approval keeps the album."
        ),
        example=(
            'The Go-Go\'s "Our Lips Are Sealed" on Beauty and the Beat: nine Library copies say '
            '"Go-Go\'s", the reviewer approved "The Go-Go\'s". Write them as given writes "The '
            'Go-Go\'s"; Converge writes "Go-Go\'s" and records the substitution.'
        ),
        interactions=(
            "Settings > Albums and releases > Rule conflicts lists it against the "
            "album-artist spelling convergence (Album artist convergence: spelling) and the "
            "repeated-titles rule (Repeated titles, which still numbers a repeated title). "
            "Research and candidate approvals keep their convergence (Approved credit "
            "spelling, Approved album spelling)."
        ),
        when_to_change=(
            "Choose Converge only when reviewers' values should converge like research values; a "
            "reviewer's value is then written unchanged only when it already uses the Library's "
            "spelling."
        ),
        safety=_WRITE_SAFE,
    ),
    "album_artist_convergence_scope": SettingDetails(
        decides=(
            "Which of an album's other Library copies an approval's album artist may converge "
            "to when Approved album spelling is `library_majority`. Converging by album title "
            "alone can take another act's credit, for example on MC Hammer's \"Too Legit to "
            'Quit" (copies say "hammer"), Brandy and Monica\'s "Never Say Never" (Brandy\'s '
            "album) and Bryan Adams's \"All for Love\" (Timmy T's album of the same title)."
        ),
        options=(
            choice(
                "same_act",
                "Only the same act · Recommended",
                "A copy's album artist counts only when it names the same act: the same "
                'spelling (case, "The", "&"/"and", typography), or a related name tied '
                "by the same release group (the applied copies of the decided release group) "
                "or the same MusicBrainz artist (the provider alias graph, the name "
                "authority's MusicBrainz id). A related name on an album of the same title is "
                "no evidence.",
            ),
            choice(
                "album_title",
                "Any related name on the album",
                "Any album artist whose words contain the other's on an album of the same title "
                "counts.",
            ),
        ),
        default=(
            "Only the same act: an album artist converges only within one act, never by album "
            "title alone, so another act's credit on an album of the same title is never taken."
        ),
        example=(
            'Brandy and Monica "The Boy Is Mine" on Never Say Never: six copies credit '
            '"Brandy". Only the same act keeps "Brandy and Monica" (another act\'s credit '
            "without a release-group or MusicBrainz tie); Any related name converges to "
            '"Brandy".'
        ),
        interactions=(
            "Works with Album artist convergence: spelling (which spelling of the act) and "
            "Approved album spelling (with `as_researched`, no album convergence at all). A "
            "reviewer's own value is written as given under Reviewer values set to Write them "
            "as given."
        ),
        when_to_change=(
            "Choose Any related name only when related names should merge by album title alone; "
            "Joan Jett & The Blackhearts and Joan Jett then merge on an album of the same title."
        ),
        safety=_WRITE_SAFE,
    ),
    "album_artist_convergence_spelling": SettingDetails(
        decides=(
            "Which spelling of one act an approval's album artist converges to on its album's "
            "copies: the preferred-spelling order (`owner_order`) or the spelling most copies "
            "use. The order is the rule-conflict detector's artist-spelling precedence: your own "
            "pick (Tools > Artist names), the band's preferred spelling (Band's preferred "
            "spellings), the name in your alphabet, the release's own billing (Act billed "
            "shorter than Plex), the recorded Plex name. The joint-album rule (Joint album's "
            "album artist) and the plain-name rule (Orchestra in the album artist) still apply."
        ),
        options=(
            choice(
                "owner_order",
                "The preferred spelling order · Recommended",
                "The first rule of the order that names one of the act's spellings decides; "
                "with none of them the album artist stays as approved (the Library's majority "
                "decides nothing). The written value's rule is reported (`value_convergence`).",
            ),
            choice(
                "library_majority",
                "The spelling most copies use",
                "The majority of the album's copies decides, except for an artist whose spelling "
                "you picked yourself in Tools > Artist names.",
            ),
        ),
        default=(
            "The spelling order: a preferred spelling, a recorded spelling, the release's billing "
            "or the Plex name is evidence of the act's name; how many copies share a spelling "
            "is not."
        ),
        example=(
            'MC Hammer\'s "Too Legit to Quit" with two "hammer" copies: the spelling order keeps '
            '"MC Hammer" unless the release bills "Hammer" (the release-billing rule) or '
            'Plex\'s name is recorded otherwise; the majority writes "hammer".'
        ),
        interactions=(
            "Settings > Albums and releases > Rule conflicts lists `library_majority` against "
            "the Plex name and the preferred spelling. Album artist convergence: scope "
            "decides which copies are the same act; Band's preferred spellings and Act billed "
            "shorter than Plex are rules of the order."
        ),
        when_to_change=(
            "Choose the majority only when the spelling most of an album's copies use should win "
            "over the preferred spellings, the billing and the Plex name."
        ),
        safety=_WRITE_SAFE,
    ),
    "frames_only_backup": SettingDetails(
        decides=(
            "By default frames-only writes keep their verified backup in the recovery folder "
            "whatever the backup strategy says, so Undo of the item's operation restores the exact "
            "bytes. The artist sort concerned is a Various Artists album-artist sort. Such writes "
            "are a tranche `frames_only` row, or Full Auto on an approval whose only change is "
            "stale frames. Under `database_history` the write would release its backup after the "
            "commit, and Undo would identify the file and explain that its backup is gone."
        ),
        options=(
            choice(
                "retain",
                "Keep the backup for Undo · Recommended",
                "The backup stays in the recovery folder; Undo of the item's "
                "`metadata_operation_id` (or stale frames rewrite undo of the receipt's "
                "`undo.operation_ids`) restores the exact bytes.",
            ),
            choice(
                "backup_strategy",
                "Follow the backup strategy",
                "Under `database_history` the backup is released after the commit: no file Undo.",
            ),
        ),
        default=(
            "Keep the backup: rewriting stale album frames already keeps it, and the tranche "
            "rows are the same rewrite at scale."
        ),
        example=(
            "A tranche `frames_only` row rewrites a file's original-date frames while Backup "
            "strategy is `database_history`. With Keep the backup, Undo of its operation "
            "restores the file; with Follow the backup strategy, Undo is refused."
        ),
        interactions=(
            "Backup strategy decides every other write; backups follow Retention (days) and "
            "the recovery limit (Maximum recovery space)."
        ),
        when_to_change=(
            "Choose the backup strategy only when the recovery volume cannot hold one backup "
            "per frames-only write (about the file's size each)."
        ),
        safety=(
            "The write itself is unchanged; a kept backup is an exact copy bound by size and "
            "SHA-256, and nothing is ever deleted."
        ),
    ),
    "title_repeat_suffix": SettingDetails(
        decides=(
            "Whether a song title repeated inside one album or show (one folder, one album "
            'title and album artist) gets "(2)", "(3)" on its later copies, in album order '
            '(disc, track), so every file gets the standard "{artist} - {title}" name. '
            "tranche preview numbers a document's values rows (`title_repeats`); a "
            "standardized name a distinct track of the same show holds is written numbered "
            "with the values row that numbers its title (`title_row`); title repeats check "
            "lists the Library's repeats and their rows."
        ),
        options=(
            choice(
                "numbered",
                "Number the later copies · Recommended",
                "The first copy keeps the plain title; each later copy takes the smallest free "
                "number from 2 (a copy the document does not decide holds its own).",
            ),
            choice(
                "off",
                "Leave them as they are",
                "Titles are written as decided; a taken standardized name keeps the file's "
                "current name, and the audit lists the albums without "
                "proposals.",
            ),
        ),
        default=(
            'Number the later copies: every file of a show can then take the standard "{artist} '
            '- {title}" name, and the numbers follow the album order.'
        ),
        example=(
            'Grateful Dead, Barton Hall, Cornell 1977-05-08: "Saint Stephen" twice; the second '
            'is written "Saint Stephen (2)" and named "Grateful Dead - Saint Stephen (2)". A '
            'show with "Jam" five times gets Jam, Jam (2) ... Jam (5).'
        ),
        interactions=(
            "Settings > Albums and releases > Rule conflicts: the rule numbers a reviewer's "
            "repeated title even under Reviewer values set to Write them as given, and a copy "
            "of the same audio holding the name is a duplicate, never numbered (Taken file "
            "names)."
        ),
        when_to_change=(
            "Choose Leave them only for albums whose repeated titles are distinct songs the "
            "reviewers name themselves."
        ),
        safety=_WRITE_SAFE,
    ),
    "tranche_source_checks": SettingDetails(
        decides=(
            "What a tranche does with files never integrity-audited or without a usable "
            "fingerprint. Refused, such a row waits for a manual the audio-integrity check "
            "and a retry tranche (`source_recovery_required`); checked, no file is written "
            "with its fingerprint missing or its integrity unchecked. " + _TRANCHE
        ),
        options=(
            choice(
                "run_missing",
                "Check them during the freeze · Recommended",
                "The freeze audits the writing items' unaudited files (journaled as always) and "
                "fingerprints the ones without a fingerprint (with the decode fallback); each "
                "checked item records `source_checks` and its standing refusal is taken in "
                "again; the retry round treats a missing audit as fixable (`audit_missing`).",
            ),
            choice(
                "refuse",
                "Refuse them at the write",
                "Full Auto refuses them `source_recovery_required`.",
            ),
        ),
        default=(
            "Check them during the freeze: the job writes these files without a manual audit and "
            "a retry tranche, and only after their checks."
        ),
        example=(
            "A tranche holds untagged FLAC clips (an advertising jingle, a novelty song) that no "
            "integrity check has read: they are audited and fingerprinted during the freeze and "
            "written in the same job."
        ),
        interactions=(
            "Fingerprint decode fallback decides how a fingerprint fpcalc cannot finish is "
            "made; Tranche retry round runs the retry round; a damaged file stays refused and "
            "is listed with replacement copies (Damaged sources in the receipt)."
        ),
        when_to_change=("Choose Refuse when the NAS cannot take the extra reads during a freeze."),
        safety=("The checks only read the files; a damaged file is never written. " + _WRITE_SAFE),
    ),
    "fingerprint_decode_fallback": SettingDetails(
        decides=(
            "How a fingerprint is made when fpcalc cannot read a file to its end (an error at "
            "a corrupt frame, or a fingerprint clearly shorter than the file, such as a few "
            "dozen sub-fingerprints for a whole song). Every fingerprinting path reads it: "
            "fingerprinting, Fingerprint missing files, the processing pipeline, the research "
            "completion pass and the tranche's source checks."
        ),
        options=(
            choice(
                "decode_on_failure",
                "Decode and fingerprint again · Recommended",
                "ffmpeg decodes the file error-tolerantly (`-err_detect ignore_err`, mono 11025 "
                "Hz) into a temporary copy that fpcalc fingerprints; the longer fingerprint is "
                "kept and the copy deleted.",
            ),
            choice(
                "raw_only",
                "Keep fpcalc's own result",
                "A failure stays failed (the source-bound anchor lets research use the tags) and "
                "a short fingerprint is kept.",
            ),
        ),
        default=(
            "Decode and fingerprint again: one corrupt frame then no longer leaves a song without "
            "a usable fingerprint."
        ),
        example=(
            "A Steely Dan MP3 with one corrupt frame at 0:07: fpcalc's 57 sub-fingerprints "
            "matched nothing; the decoded fingerprint covers the first 120 s and matches."
        ),
        interactions=(
            "Needs ffmpeg (ffmpeg executable); an MP3 is first tried as a repaired temporary copy."
        ),
        when_to_change="Choose Keep fpcalc's result when ffmpeg is not installed.",
        safety=(
            "The source is only read; the temporary copy is always deleted and no audio is kept."
        ),
    ),
    "tranche_damaged_source_report": SettingDetails(
        decides=(
            "What a tranche receipt's `needs_good_copy` block lists for each damaged source "
            "(`source_recovery_required`), so a damaged file at write time does not end up on a "
            "hand-made list of replacements. " + _TRANCHE
        ),
        options=(
            choice(
                "with_candidates",
                "With replacement copies · Recommended",
                "Each damaged file with its fingerprint twins and the other copies of the "
                "same song (title, act, length), ranked by audio quality (lossless, VBR, bit "
                "rate), and a follow-up the duplicate removal preview of the file and the "
                "best copy.",
            ),
            choice(
                "list_only",
                "The damaged files only",
                "Each damaged file with its damage, no candidates.",
            ),
        ),
        default=(
            "With replacement copies: the receipt already names the best copy and the preview "
            "that replaces the damaged file."
        ),
        example=(
            'A damaged MP3 of Johnnie Taylor\'s "Disco Lady": the receipt names a FLAC copy whose '
            "fingerprint matches and the preview that replaces the damaged MP3 through the "
            "duplicates lane."
        ),
        interactions=(
            "The duplicates lane's rules decide the replacement (`duplicate_copies_*`); "
            "Fingerprint alignment window is the twins' alignment window."
        ),
        when_to_change="Choose The damaged files only to keep receipts short.",
        safety=(
            "Read-only: a replacement is never automatic; it goes through the duplicates "
            "lane's preview and confirmation (the recovery folder, never a deletion)."
        ),
    ),
    "write_display_only_spelling": SettingDetails(
        decides=(
            "Whether a spelling a reviewer's values name exactly is written when it differs from "
            "the file's only in display: case, a typographic apostrophe or quote, an ellipsis. "
            "Without it such a row finds nothing to write."
        ),
        options=(
            choice(
                "when_decided",
                "Write them when decided · Recommended",
                "The row is written; the item says `display_equal_written` (its fields) and the "
                "receipt counts them.",
            ),
            choice(
                "never",
                "Never",
                "The row writes nothing for them; the item says `display_equal_skipped` and the "
                "pilot reads it back as already as decided.",
            ),
        ),
        default=(
            "Write them when decided: a reviewer who names a spelling exactly decided its display "
            "too."
        ),
        example=(
            'A values row naming the album "Rumours" for a file tagged "rumours", or "Don\'t '
            "Stop\" with a straight apostrophe for the file's typographic one."
        ),
        interactions=(
            "Only reviewers' values (Approve with my values, values decisions); research "
            "proposals keep the file's spelling."
        ),
        when_to_change="Choose Never to leave display differences to the Library's tags.",
        safety=_WRITE_SAFE,
    ),
    "tranche_filename_collisions": SettingDetails(
        decides=(
            "What a write does when its standardized file name is taken by another file (Full "
            "Auto and Apply through the automation service)."
        ),
        options=(
            choice(
                "report_duplicates",
                "Duplicates lane or a numbered name · Recommended",
                "The holder is compared with the duplicate model: the same audio keeps the "
                "file's name and the receipt names a follow-up duplicates preview; other audio "
                'takes the first free numbered name ("Artist - Title (2).mp3"), reported '
                "(`filename_numbered`).",
            ),
            choice(
                "attention_only",
                "Attention only",
                'The file keeps its current name and the item asks for attention ("the '
                'standardized file name is taken").',
            ),
        ),
        default=(
            "Duplicates lane or a numbered name: a copy of the same audio belongs in the "
            "duplicates lane and a different recording can take a numbered name, so no taken "
            "name waits for a person."
        ),
        example=(
            '"Grateful Dead - Sugaree.mp3" holds a Steal Your Face copy; a Reckoning copy of '
            'other audio is written "Grateful Dead - Sugaree (2).mp3"; a byte-identical copy '
            "keeps its name for the duplicates lane."
        ),
        interactions=(
            "The repeated-titles rule (Repeated titles) numbers a distinct track of the same "
            "show with its title too; the desktop's own Review Apply keeps the current name "
            "and shows the collision."
        ),
        when_to_change="Choose Attention only to decide every taken name by hand.",
        safety=(
            "The file holding the name is only read, never moved, renamed or deleted. "
            + _WRITE_SAFE
        ),
    ),
    "approval_conflict_seconds": SettingDetails(
        decides=(
            "Within how many seconds a second approval of one file that names other values is "
            "flagged (`approval_conflict` in its result); Finding contradicting approvals "
            "lists the files whose written approval such a later approval superseded "
            "(`superseded_approvals`). Two approvals a moment apart usually mean a script "
            "recorded a row twice or two reviewers decided one file."
        ),
        options=(
            level("1-4 seconds", "Only approvals in the same moment are flagged."),
            level(
                "5-60 seconds",
                "Approvals seconds apart (a script recording rows twice, two reviewers) are "
                "flagged too.",
            ),
        ),
        default=(
            "5 seconds: it flags approvals seconds apart, such as a script recording a row twice "
            "or two reviewers deciding one file."
        ),
        example=(
            'A script approves a file as "The Masters" and, 0.14 s later, as "Nilsson '
            'Schmilsson": the second result names the first, the newer approval is written, and '
            "the audit lists the file for a follow-up write."
        ),
        interactions=(
            "The newest approval is always the one written; the audit's follow-up rewrites go "
            "through `library.approved_contradictions.rewrite.*`."
        ),
        when_to_change="Raise it when decisions are recorded by slow scripts.",
        safety="Reporting only: no approval is changed or withdrawn.",
    ),
    "album_date_film_premiere": SettingDetails(
        decides=(
            "Wikidata gives Pretty in Pink's film premiere, 1986-01-29: by default that date "
            "dates nothing and the album keeps 1986, or its own 1986-02-28, while Accept it "
            "writes the premiere. Deep Research reads it when catalogs date an album: a Wikidata "
            "film or TV entity linked as the album is the film, not the album, and its "
            "publication date is the premiere."
        ),
        options=(
            choice(
                "ignore",
                "Ignore a premiere · Recommended",
                "A film or TV entity's publication date dates nothing (neither corroborates nor "
                "refines the album's date).",
            ),
            choice(
                "allow",
                "Accept it",
                "Its date counts like an album's (the fuller-date rule could write it as the "
                "album's date).",
            ),
        ),
        default=(
            "Ignore a premiere: a premiere is the film's date, not the release date of its "
            "soundtrack album."
        ),
        example=(
            "Pretty in Pink: MusicBrainz says 1986, Wikidata's film says 1986-01-29 (the "
            "premiere); Ignore keeps 1986 (or the soundtrack's own 1986-02-28), Accept writes "
            "the premiere."
        ),
        interactions=(
            "The fuller-date rule (Fuller date no source contradicts) and the "
            "implausible-MusicBrainz-date rule (MusicBrainz date that looks wrong) date the "
            "album from what remains. Research version 41 researches again the soundtrack "
            "runs whose lead took a fuller date."
        ),
        when_to_change=(
            "Choose Accept only when a film's premiere date should count like an album's date."
        ),
        safety=_RESEARCH_SAFE,
    ),
    "fingerprint_window_compare": SettingDetails(
        decides=(
            "Whether two fingerprints the whole-file bit error cannot decide are compared in "
            "15-second windows, each aligned at its best offset: every window at 0.15-0.27 at "
            "one shift is another mix of the same take, 0.36-0.43 at scattered shifts another "
            "recording, matching windows at jumping shifts an edit or overlay. Research's near "
            "matches, the contradictions audit's pair identity and the hold memory's "
            "same-recording test read it."
        ),
        options=(
            choice(
                "on",
                "On · Recommended",
                "A near match that is another recording or an edit takes no album version under "
                "the near-match mix rule (an edit is a recording of its own); the audit calls "
                "such a pair different and a same-take mix near; a hold reaches a copy whose "
                "windows all match.",
            ),
            choice(
                "off",
                "Off",
                "The whole-file bit error decides alone.",
            ),
        ),
        default=(
            "On: the whole-file bit error cannot tell another mix of the same take from another "
            "recording or an edit; the windows can."
        ),
        example=(
            'Al Green "Heaven" (another mix of the same take: 0.15-0.27 at zero shift) keeps '
            "its album version; Coolio's re-recording (0.36-0.43 at random offsets) does not; "
            'the Jock Jams "Timber" mix matches at shifted offsets: an edit.'
        ),
        interactions=(
            "The near-match mix rule (Soundtrack mix close to the album version) and the "
            "remix-titled closest-version rule (Closest album version titled a remix); the "
            "radio-edit recording rule (Radio edit on a collection); the contradictions "
            "audit's recording identity (Contradiction audit recordings). Research version 41 "
            "researches again the runs whose lead came from a near match."
        ),
        when_to_change=(
            "Choose Off only when the whole-file bit error should decide alone; a near match "
            "then takes an album version without telling a mix from a re-recording or an edit."
        ),
        safety=_RESEARCH_SAFE,
    ),
    "stereo_rerecording_signal": SettingDetails(
        decides=(
            "What happens when a stereo file's leading research proposal was first released "
            "before stereo records (First stereo year): a stereo copy of a mono-era hit is a "
            "re-recording. The file is real stereo when the side signal (L-R) of its decode "
            "is within 30 dB of the mid signal."
        ),
        options=(
            choice(
                "hold",
                "Hold for Review · Recommended",
                "The lead is marked a re-recording and Full Auto holds the track for Review "
                "(`stereo_rerecording`, an identity hold).",
            ),
            choice(
                "report",
                "Note it only",
                "The lead is marked (informational) and written as research decided.",
            ),
            choice("off", "Do not check", "No stereo measurement."),
        ),
        default=(
            "Hold for Review: writing a re-recording to the original mono single would give it "
            "the wrong release; a reviewer decides the re-recording's own release."
        ),
        example=(
            'A stereo "Love Is a Many-Splendored Thing" against the Four Aces\' 1955 mono '
            "single: held, so the re-recording's own release is decided in Review."
        ),
        interactions=(
            "Like the longer-take rule (Longer take) and the tag-year rule (Re-recordings "
            "against the tag year), a recording rule; needs ffmpeg (ffmpeg executable). "
            "Research version 41 researches again the stereo files whose lead predates 1958."
        ),
        when_to_change=(
            "Choose Note it only when the Library's stereo copies of old hits are known "
            "reissues of the original mono master in fake stereo."
        ),
        safety=_RESEARCH_SAFE,
    ),
    "stereo_era_first_year": SettingDetails(
        decides=(
            "A lead proposal released earlier but matched to a stereo file marks a re-recording, "
            'so the default 1958 spares Ned Miller\'s 1962 single "From a Jack to a King", which '
            "1963 would flag."
        ),
        options=(
            level("1955-1957", "Only the earliest mono years count."),
            level("1958-1970", "Later mono releases count too (stereo LPs began in 1958)."),
        ),
        default="1958: stereo LPs were first sold in 1958.",
        example=(
            'Ned Miller "From a Jack to a King" (1962 single): with 1963 its stereo copy would '
            "count as a re-recording; with 1958 it does not."
        ),
        interactions="Read only when Stereo re-recordings is not off.",
        when_to_change=(
            "Raise it for genres whose singles stayed mono into the 1960s (country, soul)."
        ),
        safety=_RESEARCH_SAFE,
    ),
}
