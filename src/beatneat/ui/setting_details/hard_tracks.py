"""Explanations of the hard-track evidence rows (0.8.37 part AC).

Research's proposals under a threshold gather evidence from sources research did not use before:
Apple's song search, Apple's first-edition year, the folder's track
lengths against release tracklists, the Live Music Archive, a backup copy's tags and the words
sung in the file. Every source is off by default; evidence never changes a proposal and never
writes.
"""

from __future__ import annotations

from beatneat.ui.review_messages import LOCAL_LYRICS_DECIDES
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_SAFETY = (
    "Evidence is only added to the candidates: a proposal's values, rank and confidence stay, "
    "nothing is written, and Review stays the only way to a write. A source that fails or "
    "answers nothing adds nothing."
)

DETAILS: dict[str, SettingDetails] = {
    "lyrics_lookup": SettingDetails(
        decides="Whether Review can look up lyrics for a track with no lyrics in its tags.",
        options=(
            choice("off", "Off", "Review offers no lyrics lookup."),
            choice(
                "fill_empty",
                "Fill empty lyrics in Review",
                "Look up lyrics from LRCLIB and show the exact text before writing it.",
            ),
        ),
        default="Off. Enable this setting to choose when to look up lyrics.",
        interactions=(
            "Requires online provider lookups. Sung words as evidence is a separate setting "
            "for identification."
        ),
        when_to_change="Enable this when you want to add lyrics one track at a time in Review.",
        safety=(
            "LRCLIB receives the artist, title, album and duration. Apply requires a separate "
            "confirmation and keeps a verified backup for Undo. Existing lyrics are kept."
        ),
        example="Open More > Look up lyrics in Review. Read the proposal before choosing Write.",
    ),
    "local_lyrics_enabled": SettingDetails(
        decides=LOCAL_LYRICS_DECIDES.text,
        options=(
            on("Compare both sides and confirm one copy at a time."),
            off("Keep local lyrics copying off."),
        ),
        default="Off. Turn it on to use your own lyrics files.",
        interactions=(
            "Works offline even with Lyrics lookup and Tag editor off. A later edit leaves "
            "the other copy alone. Turning this off stops new copies. Files it wrote before "
            "still follow their songs."
        ),
        when_to_change="Turn it on to take lyrics to another player or fill an empty lyrics tag.",
        safety=(
            "Choose one version in the tag or an exact UTF-8 file. Existing words and files "
            "stay in place. BeatNeat keeps a verified backup and offers Undo."
        ),
        example="River.mp3 gets River.lrc for timed words or River.txt for plain words.",
    ),
    "lyrics_write_lrc": SettingDetails(
        decides="Whether a confirmed lyrics write also creates a synced lyrics file.",
        options=(
            on("Also create an .lrc file when LRCLIB returns synced lyrics."),
            off("Write reviewed lyrics to the audio tags and leave existing lyrics files alone."),
        ),
        default="Off. The reviewed lyrics write applies to the audio file's tags only.",
        interactions=(
            "Requires Lyrics lookup and a reviewed synced result. Rename carries a matching "
            "lyrics file with the track when its name matches a single audio file."
        ),
        when_to_change="Turn it on when your player reads synced lyrics from files.",
        safety=(
            "Review shows the exact .lrc path and synced text. A file at that path blocks "
            "the paired write. Undo restores the previous tags and removes the created file."
        ),
        example="Track.mp3 gets a reviewed Track.lrc beside it.",
    ),
    "research_confidence_threshold_percent": SettingDetails(
        decides="The percentage needed for a field to count as confident with calibrated routing.",
        options=(
            level("80 to 94 %", "Let more fields with independent evidence count as confident."),
            level(
                "95 to 99 %",
                "Require a stronger calibrated probability before a field counts as confident.",
            ),
        ),
        default="95 %. This retains the existing threshold for corroborated fields.",
        interactions="Applies to the Review list, selected proposal, Why panel and Full Auto.",
        when_to_change="Raise it to reserve automatic writes for proposals with stronger evidence.",
        safety="A field still needs two independent kinds of evidence.",
        example=(
            "At 95 percent, a field at 94 percent stays below the automatic threshold. "
            "Confident fields also need two independent kinds of evidence."
        ),
    ),
    "accuracy_report_schedule": SettingDetails(
        decides=(
            "On Monthly the server makes the report as an operation run on the chosen day and "
            "time, or soon after starting if it missed that time; Off leaves reports to Analytics "
            "on request. The report shows how often the proposals called confident were right in "
            "your latest decisions."
        ),
        options=(
            choice(
                "monthly",
                "Monthly",
                "The server makes a report each month on the chosen day at the chosen time, "
                "or soon after it starts when it missed that time.",
            ),
            choice("off", "Off", "Make a report only when you ask for one in Analytics."),
        ),
        default="Monthly. The report only reads decisions, so it is cheap and safe to run.",
        interactions=(
            "The background server runs it as an operation run with Pause, Continue and Cancel. "
            "Analytics > Accuracy shows each report; Run report now makes one at any time."
        ),
        when_to_change="Turn it off when you only want reports on request.",
        safety="It reads the database and stores one small report. It never changes a file.",
        example="On 1 December the server reports on the decisions of the 30 days before.",
    ),
    "accuracy_report_day": SettingDetails(
        decides=(
            "With 15, the report on 15 March measures the decisions since mid-February, so each "
            "report covers the month before its date, and a missed date runs soon after the "
            "server next starts."
        ),
        options=(
            level("1", "The first of the month, so each report covers the month before."),
            level("2 to 28", "That day of every month; every month has days 1 to 28."),
        ),
        default="1: the first of the month, so each report covers the month before.",
        interactions=(
            "Used only when Accuracy report is Monthly. A day the server missed runs soon "
            "after it next starts."
        ),
        when_to_change="Pick the day after you usually catch up on Review.",
        safety="Changing it writes nothing; the report itself only reads the database.",
        example="With 15, the report on 15 March measures the decisions since mid-February.",
    ),
    "accuracy_report_time": SettingDetails(
        decides=(
            "At the default 04:00 the report starts at night while nobody is deciding in Review, "
            "and a time the server was not running is caught up soon after it next starts."
        ),
        options=(
            level("00:00-05:59", "At night or early morning (04:00 is the default)."),
            level("06:00-23:59", "In the day or evening, while the server is usually on."),
        ),
        default="04:00: at night, when nobody is deciding in Review.",
        interactions=(
            "Used with Accuracy report day. A time the server was not running for is caught up "
            "soon after it starts."
        ),
        when_to_change="Pick a time the background server is usually running.",
        safety="Changing it writes nothing; the report itself only reads the database.",
        example="21:30 on day 1: the report runs on the evening of the first.",
    ),
    "accuracy_report_window_days": SettingDetails(
        decides=(
            "At 90 days the report on 1 March covers the decisions since early December, giving "
            "narrower error bars, while 7 to 29 days follow recent changes closely with fewer "
            "decisions."
        ),
        options=(
            level("7 to 29 days", "Follow recent changes closely, with fewer decisions."),
            level("30 to 365 days", "Measure more decisions for narrower error bars."),
        ),
        default="30 days. A month of decisions matches the monthly report.",
        interactions=(
            "A band below Accuracy report minimum decisions is too small to suggest a refit. "
            "Lengthen the window when you decide few tracks a month."
        ),
        when_to_change="Lengthen it when the report says too few to judge.",
        safety="It changes only what the report reads; no file or decision changes.",
        example="At 90 days, a report on 1 March measures the decisions since early December.",
    ),
    "accuracy_report_min_decisions": SettingDetails(
        decides=(
            "Below this count in the selected report window, a band says Too few to judge and "
            "cannot suggest a refit; each report also saves the minimum it used, so later edits "
            "keep its history meaningful."
        ),
        options=(
            level(
                "1-10,000 decisions", "Apply the same minimum to the whole report and each band."
            ),
            level("Larger counts", "Wait for more decisions before a band can suggest a refit."),
        ),
        default="30 decisions in each band, using the selected report window.",
        interactions="Each report saves this minimum so later edits leave its history meaningful.",
        when_to_change="Raise the minimum when you want a larger sample in each reported band.",
        safety="The minimum changes what the report concludes and applies no refit.",
        example="At 40, a band with 39 decisions says Too few to judge and draws no conclusion.",
    ),
    "confidence_refit_min_examples": SettingDetails(
        decides=(
            "At 600, no preview model is fitted until 600 decided proposals have a usable answer, "
            "and the lowest value, 100, leaves about 20 proposals in each of the five validation "
            "folds."
        ),
        options=(
            level(
                "100-100,000 examples",
                "The lower bound allows about 20 proposals in each of the five validation folds.",
            ),
            level("Larger counts", "Review more proposals before the preview fits a model."),
        ),
        default="500 examples before a confidence refit can build a preview.",
        interactions="The accuracy report may suggest a refit before this many examples exist.",
        when_to_change="Raise the minimum to make the preview learn from more examples.",
        safety="The preview still needs explicit confirmation to activate its model.",
        example="At 600, the preview waits until 600 decided proposals have a usable answer.",
    ),
    "accuracy_report_refit_rule": SettingDetails(
        decides=(
            "By default a refit is suggested only when even the top of the confident band's 95 % "
            "interval falls below the target, the confidence threshold, and the suggestion "
            "appears in Analytics and the Tools check-up."
        ),
        options=(
            choice(
                "interval_below",
                "When the whole interval is below the target",
                "Suggest it when even the top of the 95 % interval of the confident band is "
                "below the target.",
            ),
            choice(
                "estimate_below",
                "When the measured share is below the target",
                "Suggest it as soon as the confident band's measured share is below the target.",
            ),
            choice("never", "Never", "Report the accuracy without suggesting a refit."),
        ),
        default=(
            "When the whole interval is below the target. The target is the confidence "
            "threshold, 95 % by default."
        ),
        interactions=(
            "A suggestion shows in Analytics and as a finding in the Tools check-up. Preview "
            "the refit there to compare the model before and after, then confirm to apply it."
        ),
        when_to_change="Choose the measured share to hear about a drop sooner.",
        safety=(
            "A refit is never applied on its own: it needs your confirmation, and Undo "
            "restores the previous model. No file is changed."
        ),
        example=(
            "Confident proposals right 91 % of the time, 88 to 93 % at 95 % confidence, "
            "suggest a refit."
        ),
    ),
    "research_hard_track_threshold": SettingDetails(
        decides=(
            "At the default 85 %, a lead proposal scoring 0.72, or a track with none, gets the "
            "enabled sources' evidence before Review while one scoring 0.97 does not; raising it "
            "costs more requests. A track whose lead proposal is under the threshold, or with no "
            "proposal, is a hard track, and its evidence comes from the sources turned on below."
        ),
        options=(
            choice("below_80", "Below 80 %", "Only proposals under 0.80 gather evidence."),
            choice(
                "below_85",
                "Below 85 % · Recommended",
                "Proposals under 0.85 gather evidence: in a measured library about half of "
                "them were wrong as proposed.",
            ),
            choice("below_90", "Below 90 %", "Proposals under 0.90 gather evidence."),
            choice("below_95", "Below 95 %", "Proposals under 0.95 gather evidence."),
        ),
        default=(
            "Below 85 %: reviewers kept 55 % of the proposals under 0.85 as proposed, against "
            "79-89 % above it."
        ),
        example=(
            "A proposal scored 0.72 gathers the enabled sources' evidence before it reaches "
            "Review; one scored 0.97 does not."
        ),
        interactions=(
            "Read with Confidence shown and acted on (score or calibrated value). Nothing "
            "happens while every source below is off."
        ),
        when_to_change=(
            "Raise it to gather evidence for more proposals (more requests and time per track); "
            "lower it to keep research faster."
        ),
        safety=_SAFETY,
    ),
    "research_confidence_routing": SettingDetails(
        decides=(
            "Which confidence Review shows, what Full Auto writes and what Hard tracks "
            "compares: research's score, or the evidence confidence calibrated on reviewers' "
            "decisions (per field, song, album and date, from the independent kinds of "
            "evidence behind a proposal: the fingerprint, MusicBrainz, Discogs, a store, "
            "Wikidata, the file's length, its own tags and name, the sung words, the Live "
            "Music Archive, a backup copy, the folder's track lengths and your earlier "
            "decisions)."
        ),
        options=(
            choice(
                "score",
                "The score",
                "Review shows research's score and Full Auto's gates work as they always have.",
            ),
            choice(
                "calibrated",
                "Evidence confidence",
                "Review shows the evidence confidence (the share of such proposals reviewers kept "
                "as proposed). Full Auto needs the configured confidence percentage and two "
                "independent kinds of evidence for a field. Two stores count as one kind. "
                "A field that falls short displays at least one percentage point below "
                "the threshold. A proposal whose song is "
                "confident but whose album or date is not writes the song's fields and leaves the "
                "album and date in Review.",
            ),
        ),
        default=(
            "The score, so nothing changes until you choose. The evidence confidence is built for "
            "95 % precision on what is shown as confident: on a "
            "copy of a 190,000-track library, cross-validated on 22,630 decided proposals, it "
            "holds 28.4 % of them confident at 96.9 % precision, where no score threshold reaches "
            "95 % (the score's best, 0.99 or more, holds 34 % at 90.9 %). Of Full Auto's 15,375 "
            "automatic research approvals there, 56 % stay fully automatic (98.3 % of those a "
            "person looked at again were kept, against 95.0 % for all of them), 39 % write only "
            "the song's fields and 5 % wait for Review."
        ),
        example=(
            "A proposal scored 0.97 whose album only MusicBrainz names: under the evidence "
            "confidence its song is confident (the fingerprint and MusicBrainz agree), its album "
            "is not (one kind of evidence), so Full Auto writes the title and artist and Review "
            "asks about the album."
        ),
        interactions=(
            "Read with Hard tracks (the hard-track sources run for proposals under it) and "
            "Moderate evidence (hold_track holds the whole track when the album or date is "
            "not confident). Candidates stored before the evidence confidence existed show "
            "the calibrated score until Updating evidence confidence works theirs out."
        ),
        when_to_change=(
            "Choose the evidence confidence for proposals shown as confident to be right at "
            "least 95 % of the time, at the cost of more album changes reviewed by hand."
        ),
        safety=_SAFETY
        + " The evidence confidence only ever holds back an automatic write; it never makes one.",
    ),
    "research_catalog_identity_evidence": SettingDetails(
        decides=(
            "Turned on, Apple receives only each hard track's artist and title; a song by that "
            "artist and title within a few seconds of the file's length names the recording, and "
            "its earliest album is suggested. Deezer is never asked to identify a song: its terms "
            "rule that out, so the store is not offered here."
        ),
        options=(
            choice("off", "Off · Recommended", "The stores stay catalogue corroboration only."),
            choice(
                "apple",
                "Apple",
                "Apple's song search is asked for each hard track; only the artist and title "
                "are sent.",
            ),
        ),
        default="Off: a new external source is your choice. Text only is sent.",
        example=(
            'A file of "Plush" at 5:13: Apple lists the 5:13 take on Core (1992) and a 5:14 '
            "take on a 2017 deluxe edition; the suggestion is Core, 1992. Settings saved by an "
            "earlier version as Apple and Deezer open as Apple, and Activity notes the change "
            "once."
        ),
        interactions=(
            "Apple's rate is Apple iTunes requests per second. Corroboration needs two "
            "independent sources, so Apple alone never corroborates a suggestion. "
            "First-edition year from stores uses the same Apple search. Deezer still offers "
            "covers (Covers and art), which this setting does not change."
        ),
        when_to_change="Turn it on for more album and version evidence on hard tracks.",
        safety=_SAFETY,
    ),
    "research_catalog_first_edition_date": SettingDetails(
        decides=(
            "When a hard track's proposed album has no date, a catalog's year for the same "
            "song and album can be offered in Review."
        ),
        options=(
            choice(
                "off",
                "Off · Recommended",
                "Dates come from MusicBrainz and the catalogues as before.",
            ),
            choice(
                "review",
                "Offer it in Review",
                "Apple's year for the same album and song fills a missing date in a separate "
                "Review proposal. A person decides whether to use it.",
            ),
        ),
        default="Off until you turn it on; it is never written without review.",
        example=(
            "MusicBrainz returns the album without a date. Apple lists 1969 for the same album "
            "and song, so Review offers 1969."
        ),
        interactions=(
            "Uses the same store searches as Store songs as evidence. A Discogs master year "
            "joins when Discogs search is on (Discogs catalog). Apple and Discogs both fill "
            "missing years."
        ),
        when_to_change="Turn it on when MusicBrainz lacks first editions of older albums.",
        safety=_SAFETY,
    ),
    "research_album_sequence_evidence": SettingDetails(
        decides=(
            "Turned on, research asks MusicBrainz for up to five releases per hard track, and "
            "once 80 % of at least four compared folder tracks match within seconds, the file's "
            "release, position and title become evidence. The folder's tracks, in track-number "
            "order, are compared with the tracklists of the candidates' releases and of a release "
            "search by the folder's album, artist and track count."
        ),
        options=(
            choice("off", "Off · Recommended", "No folder comparison."),
            choice(
                "on",
                "On",
                "When four or more tracks compare and at least 80 % match within seconds, the "
                "release and the file's position and title on it become evidence.",
            ),
        ),
        default="Off: it asks MusicBrainz for up to five releases per hard track.",
        example=(
            "A folder of 12 tracks whose lengths match a 1977 LP's within 2 s: the file at "
            "position 4 is that LP's track 4."
        ),
        interactions="Uses the MusicBrainz mirror when MusicBrainz mirror is set.",
        when_to_change="Turn it on for libraries that hold many whole-album rips.",
        safety=_SAFETY,
    ),
    "research_exact_edition": SettingDetails(
        decides=(
            "Whether Deep Research checks embedded edition keys and complete CD rips "
            "identified by a CUE sheet or rip log."
        ),
        options=(
            choice("off", "Off · Recommended", "Skip the edition lookup."),
            choice("on", "On", "Show a corroborated source edition under Why and Evidence."),
        ),
        default="Off. Turning it on shares only edition keys with the applicable catalog.",
        interactions=(
            "Requires online Deep Research and a current AcoustID match of at least 90 %. "
            "The edition track must agree with that recording and be within two seconds of its "
            "decoded length. Discogs release IDs and links require Discogs search, release data "
            "and a configured Discogs token."
        ),
        when_to_change="Turn it on to verify edition tags or complete, lossless CD rips.",
        safety="The result is evidence only. The original-album policy still selects the proposal.",
        example=(
            "A barcode identifies the compilation this file came from. Review shows the "
            "compilation in Why while keeping the song's original album in the proposal."
        ),
    ),
    "research_live_music_archive": SettingDetails(
        decides=(
            "Turned on, a hard track with a show date in its file or folder name is searched in "
            "the archive by artist and date, and a matching track there gives the album "
            '"YYYY-MM-DD Venue, City". A show date may read 2002-03-23, 12-28-02 or gd77-05-08; '
            "the archive is the Internet Archive's."
        ),
        options=(
            choice("off", "Off · Recommended", "Live shows are researched as before."),
            choice(
                "on",
                "On",
                "A track of that show with a matching title (or length and a resembling title; "
                "an untitled taper file by its length alone, under the act its folders name) "
                'names the show, "YYYY-MM-DD Venue, City", as the album.',
            ),
        ),
        default="Off: a new external source is your choice. Text only is sent.",
        example=(
            '"sci2003-09-26 d1t04 Close Your Eyes": the archive\'s 2003-09-26 recording of the '
            'show lists "Close Your Eyes" as track 4.'
        ),
        interactions=(
            "Read with the live-show naming settings (the genre Live Performance, show dates in "
            "albums)."
        ),
        when_to_change="Turn it on for libraries with taper recordings of live shows.",
        safety=_SAFETY,
    ),
    "research_backup_tags": SettingDetails(
        decides=(
            "Whether the tags of a hard track's copy in a backup of the library are evidence: "
            "the copy at the file's earliest known path under each Genre repair: mirror "
            "folders folder, read only."
        ),
        options=(
            choice("off", "Off · Recommended", "Backup copies are not read for research."),
            choice(
                "on",
                "On",
                "The copy's title, artist, album and year become evidence (often the ripper's "
                "original tags).",
            ),
        ),
        default="Off: it reads files on another drive or share.",
        example=(
            "A file retagged by another program keeps its original album in the backup copy, "
            "which corroborates the right candidate."
        ),
        interactions="Needs Genre repair: mirror folders (machine-local).",
        when_to_change="Turn it on when a backup copy predates later tag changes.",
        safety=_SAFETY + " Backup copies are only read, never written.",
    ),
    "research_fingerprint_release_evidence": SettingDetails(
        decides=(
            "Turned on, up to eight recordings of the stored fingerprint matches scoring 0.80 or "
            "more are looked up in MusicBrainz, and their earliest album that is no compilation, "
            "live, soundtrack or remix is suggested."
        ),
        options=(
            choice(
                "off", "Off · Recommended", "Research reads the first fingerprint matches only."
            ),
            choice(
                "on",
                "On",
                "Up to eight recordings of the stored fingerprint matches (score 0.80 or more) are "
                "looked up in MusicBrainz; no new AcoustID request is made.",
            ),
        ),
        default="Off: it adds up to eight MusicBrainz lookups per hard track.",
        example=(
            "A file whose fingerprint matches four recordings of one song: their releases include "
            "the 1969 album, which is suggested over a 1990s collection."
        ),
        interactions="Uses the MusicBrainz mirror when MusicBrainz mirror is set.",
        when_to_change="Turn it on when fingerprints are stored for most of the library.",
        safety=_SAFETY,
    ),
    "research_lyrics_evidence": SettingDetails(
        decides=(
            "Whether the words sung in a hard track are evidence: the speech add-on transcribes "
            "the file and LRCLIB's lyrics of the candidates are compared with the words."
        ),
        options=(
            choice("off", "Off · Recommended", "No transcription for research."),
            choice(
                "lrclib",
                "LRCLIB",
                "A candidate whose lyrics share at least 35 % of the transcript's word pairs is "
                "supported. Words and candidate names are sent, never audio.",
            ),
        ),
        default=(
            "Off: transcription costs minutes of processor time per track with the large model."
        ),
        example=(
            "A file tagged with another song's title: its chorus matches the lyrics of the song "
            "it really is."
        ),
        interactions="Needs Speech recognition of untitled clips set to Local faster-whisper "
        "and its model.",
        when_to_change="Turn it on for hard tracks whose fingerprint and tags fail.",
        safety=_SAFETY + " Audio never leaves the computer.",
    ),
    # 0.8.37 part AC2: accuracy round 2.
    "research_fingerprint_leads": SettingDetails(
        decides=(
            "With Every match, the releases of up to 24 agreeing recordings from the stored "
            "fingerprint matches reach the album-choice rules, at up to 21 more MusicBrainz "
            "lookups on a track than with the first three. A recording counts only when its title "
            "and artist agree with the file and its length does not conflict; every album-choice "
            "rule then decides among the albums, as for any other recording."
        ),
        options=(
            choice(
                "all",
                "Every match · Recommended",
                "Every agreeing recording of the stored fingerprint matches is opened (up to 24), "
                "and text-search hits fill the rest of the usual budget.",
            ),
            choice(
                "first_three",
                "The first three",
                "At most three agreeing recordings are opened first (the former behaviour).",
            ),
        ),
        default=(
            "Every match: on a copy of a 190,000-track library the right album was among the "
            "fingerprint's recordings' releases for 86 % of the wrong low-confidence proposals "
            "that had fingerprint matches, while research opened three of them. Measured on 44 "
            "such tracks, both choices gave equally right answers (no fix, no break): the "
            "album-choice rules already reach most of those releases another way; every match "
            "costs up to 21 more MusicBrainz lookups on a track."
        ),
        example=(
            'A file of "White Rabbit" whose fingerprint names eight recordings: the first '
            "three are a 1966 live set and two compilations; the fifth is on Surrealistic Pillow "
            "(1967), which the album rules now see and choose."
        ),
        interactions=(
            "Uses the MusicBrainz mirror when MusicBrainz mirror is set. No new AcoustID "
            "request: the stored matches are read. A change makes unsettled research run "
            "again only through Matches that confirm the tags's rules version."
        ),
        when_to_change=(
            "Choose the first three to keep research to fewer MusicBrainz requests (the public "
            "service allows one a second)."
        ),
        safety=(
            "The opened recordings pass every identity, length and release gate; nothing is "
            "written without Review or Full Auto's own gates."
        ),
    ),
    "research_tag_match_rerun": SettingDetails(
        decides=(
            "By default a track settled by a fingerprint that agrees with its tags gets one Deep "
            "Research run after an album-choice rule or setting changes, so its album meets the "
            "rules every other track meets."
        ),
        options=(
            choice(
                "on_rules_change",
                "Again when the album rules change · Recommended",
                "Each such track gets one Deep Research run under the new rules; its tags' album "
                "then meets the same album-choice rules as every other track.",
            ),
            choice(
                "never",
                "Never",
                "Such tracks keep the album their tags name (the former behaviour).",
            ),
        ),
        default=(
            "Again when the album rules change: researching them on every pass costs many "
            "provider requests, and never would leave every rule change out."
        ),
        example=(
            'Spooky Tooth "Waitin\' for the Wind" tagged with a Best Of collection, '
            "confirmed by its fingerprint: after an album-choice rule changes, it is researched "
            "once and the rules propose Spooky Two (1969) in Review."
        ),
        interactions=(
            "The first rules version recorded counts from the start, so turning it on does not "
            "research the whole library at once. Reviewer decisions that close research still "
            "close it."
        ),
        when_to_change="Choose never to save provider requests after a rules change.",
        safety="Research only proposes; Review and Full Auto's gates decide every write.",
    ),
    "research_repeat_failure_backoff": SettingDetails(
        decides=(
            "What happens to a track whose research fails the same way on every pass: the same "
            "unexpected error, or a provider's final refusal with the same reason (a passing "
            "outage keeps its own retry schedule)."
        ),
        options=(
            choice(
                "until_change",
                "Waits for a change · Recommended",
                "After two failures with the same reason and nothing changed, the automatic "
                "passes leave the track until the app version or the file changes.",
            ),
            choice(
                "every_pass",
                "Tried on every pass",
                "The track is researched, and reported failed, on every pass.",
            ),
        ),
        default=(
            "Waits for a change: nothing about the track or the app changed, so another attempt "
            "can only fail the same way; an app update or a changed file tries it again."
        ),
        example=(
            "A file whose research stops on the same unexpected error twice is skipped by later "
            "Full Auto passes until the next version is installed."
        ),
        interactions=(
            "A person can always research the track again from Review or with Deep Research; "
            "that ignores the wait. A research that ends without failing forgets the "
            "failures."
        ),
        when_to_change="Choose every pass while a provider problem is being investigated.",
        safety="Waiting only skips research; it never changes a file or a decision.",
    ),
}
