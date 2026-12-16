"""Explanations of the Plex poster, regroup, backup log, RIFF-wrapped MP3 and joint-credit rows.

Unfetchable and much smaller Plex posters in ``plex.check``; the copy a cover is uploaded as; the
poster audit's fetches, the poster repair's cover choice and the misidentified albums; the
regroup's shared containers; Plex's database backups read from its log download; the RIFF-wrapped
MP3 repair offer; joint credits' non-act tails and the single-artist check.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

DETAILS: dict[str, SettingDetails] = {
    "plex_check_unfetchable_poster": SettingDetails(
        decides=(
            "What Plex check, Plex sync and `plex.check.resync` make of an album poster Plex "
            "cannot serve (its reference answers HTTP 404 or 410, or no bytes) or that Plex "
            "does not list while the file embeds a cover. Only such an answer is a verdict: a "
            "poster Plex did not answer for (a timeout, an image that does not decode) says "
            "nothing and stays `presence_only`."
        ),
        options=(
            choice(
                "poster_missing",
                "Missing poster · Recommended",
                "Plex check reports `artwork_content_status` `poster_missing` with the item's "
                "`poster_finding` (`missing`: the image is gone; `none`: no poster) as a "
                "difference; Plex sync and the resync upload the file's own cover, and the "
                "poster step fetches it back after the write.",
            ),
            choice(
                "presence_only",
                "Presence only",
                "A poster reference counts as present whether or not Plex still has the image: "
                "the album is `presence_only` and synchronized.",
            ),
        ),
        default=(
            "Missing poster: an album whose poster Plex lost shows no cover in Plex while its "
            "files embed a good one, and only a difference makes a sync upload it."
        ),
        example=(
            "An album's poster points at a `/library/metadata/<k>/thumb/<ts>` image that "
            "answers 404 while its files embed a good cover. Presence only calls it "
            "synchronized, so no resync uploads a cover; Missing poster reports "
            "`poster_missing`, and Plex sync or the resync uploads the file's own cover."
        ),
        interactions=(
            "Read with Plex check: poster size (a poster that loads but is much smaller). The "
            "upload follows Plex poster uploads and, over Plex's 10 MB limit, Plex poster "
            "copy: longest side and Plex poster copy: JPEG quality. the Plex poster check "
            "finds the same albums library-wide and Plex posters repair preview repairs them."
        ),
        when_to_change=(
            "Choose Presence only when a poster reference should count as present whether or not "
            "Plex still serves its image."
        ),
        safety=(
            "Only the file's own embedded cover is ever uploaded, never a provider image; the "
            "media files are not touched."
        ),
    ),
    "plex_check_poster_size": SettingDetails(
        decides=(
            "Whether Plex check and the poster step after a write weigh a poster's size "
            "against the cover the file embeds: a poster less than half the cover's longer "
            "side (the cover's size capped at Plex poster copy: longest side, the most a copy "
            "sent to Plex has) is not that cover, even when the picture matches."
        ),
        options=(
            choice(
                "smaller_is_different",
                "Smaller is different · Recommended",
                "The item is `different_image` with `poster_finding` `smaller` (both sizes); the "
                "poster step uploads the cover again, and `plex.posters.repair` verifies its "
                "uploads the same way.",
            ),
            choice(
                "ignore",
                "Ignore the size",
                "Only the picture is compared (perceptual hash): a 300 px poster of the same image "
                "is `same_image`.",
            ),
        ),
        default=(
            "Smaller is different: a reviewed 3000 px cover shown as a 300 px poster is not what "
            "the review approved."
        ),
        example=(
            "After a cover-only write Plex re-creates 'The Sign' (Ace of Base) under a new rating "
            "key with a 300 px poster instead of the reviewed 3000 px cover. Ignore the size calls "
            "it the same image; Smaller is different reports `smaller` and the poster step "
            "uploads the cover again."
        ),
        interactions=(
            "Posters that do not load at all follow Plex check: unfetchable posters. The cap "
            "is Plex poster copy: longest side, so a cover larger than any copy sent to Plex "
            "is never held against its own copy."
        ),
        when_to_change="Choose Ignore the size when Plex is meant to keep small posters.",
        safety=(
            "Read-only in the check; a re-upload sends the file's own cover and is verified after "
            "the write; no media file is touched."
        ),
    ),
    "plex_poster_upload_max_pixels": SettingDetails(
        decides=(
            "For an embedded cover over 10 MB, Plex sync, resync and both repairs send a "
            "re-encoded JPEG of at most this many pixels on the longer side, and the poster size "
            "check uses that cap. A cover Plex takes as it is goes up unchanged."
        ),
        options=(
            level("600-2999", "A smaller copy: a lighter upload and a smaller poster in Plex."),
            level(
                "3000 (default)",
                "At most 3000 pixels on the longer side; smaller copies are tried only when that "
                "copy is still over 10 MB.",
            ),
            level("3001-8192", "A larger copy, when the cover is that large."),
        ),
        default=(
            "3000: reviewed covers are commonly 3000 px, and a 3000 px JPEG stays well below "
            "Plex's limit."
        ),
        example=(
            "The cover of 'Own the Night', an 11 MB 2842 px PNG, is over Plex's 10 MB limit, so "
            "Plex refuses it as it is; it goes up as a re-encoded JPEG copy and the file keeps its "
            "PNG."
        ),
        interactions=(
            "Read with Plex poster copy: JPEG quality. It also caps the cover size Plex "
            "check: poster size compares with, and Plex posters repair preview binds both "
            "upload settings into its confirmation."
        ),
        when_to_change=(
            "Lower it when Plex's posters should be lighter; raise it to keep very large covers "
            "sharper in Plex."
        ),
        safety="The file's own cover is never touched: only the copy sent to Plex is re-encoded.",
    ),
    "plex_poster_upload_jpeg_quality": SettingDetails(
        decides=(
            "Plex sync, resync and both repairs re-encode a cover over 10 MB at this level, so 90 "
            "sends the 11 MB 'Own the Night' PNG as a sharp JPEG while the file keeps its PNG. "
            "Only when that copy is still over Plex's 10 MB upload limit are smaller, "
            "lower-quality copies tried."
        ),
        options=(
            level("50-89", "A smaller, softer copy."),
            level("90 (default)", "A sharp copy at a fraction of the cover's bytes."),
            level("91-100", "A larger copy, closer to the cover."),
        ),
        default="90: sharp at poster size and far under Plex's limit for a 3000 px copy.",
        example=(
            "'Own the Night' (an 11 MB 2842 px PNG that Plex refuses as it is) is sent as a JPEG "
            "copy at quality 90; the file keeps its PNG cover."
        ),
        interactions=(
            "Read with Plex poster copy: longest side wherever a cover is uploaded (Plex "
            "sync, the resync, the folder-art repair, `plex.posters.repair`); the repair's "
            "confirmation binds it."
        ),
        when_to_change="Lower it for lighter uploads; raise it when the posters show compression.",
        safety=(
            "Only the copy is re-encoded; the embedded cover and the media files stay as they are."
        ),
    ),
    "plex_poster_audit_workers": SettingDetails(
        decides=(
            "The poster audits and the repair's plan read each poster once, this many at a time; 4 "
            "finishes a whole library without crowding a NAS-hosted server, and up to 16 suits a "
            "fast one."
        ),
        options=(
            level("1", "One fetch at a time."),
            level("4 (default)", "Four fetches at once."),
            level("5-16", "Faster on a server that keeps up."),
        ),
        default=(
            "4: an audit of the whole library finishes in reasonable time without crowding a "
            "NAS-hosted Plex."
        ),
        example=(
            "In a library of about 10,000 Plex albums the audit reads each album's poster once, "
            "in rating-key order, a page at a time or streamed to a report, four fetches at once "
            "by default."
        ),
        interactions=(
            "The audit is paged (`offset`, `limit`, `next_offset`) or streamed (`report`); "
            "its classes follow Plex poster repair: cover choice and Plex poster audit: "
            "misidentified albums."
        ),
        when_to_change="Lower it when Plex slows down during an audit; raise it on a fast server.",
        safety="Read-only: posters are fetched, never written; no media file is written.",
    ),
    "plex_poster_repair_cover_choice": SettingDetails(
        decides=(
            "Which embedded cover `plex.posters.repair` uploads for an album whose Plex "
            "poster is missing, and which albums the Plex poster check calls `repairable`: "
            "the covers of the album's tracks are grouped by perceptual hash and counted."
        ),
        options=(
            choice(
                "strict_majority",
                "Strict majority · Recommended",
                "The cover more than half of the album's covered tracks embed; otherwise the "
                "album is held `covers_disagree` for a reviewer.",
            ),
            choice(
                "plurality",
                "The most common cover",
                "The cover most tracks embed, even without a majority; a tie stays "
                "`covers_disagree`.",
            ),
        ),
        default=(
            "Strict majority: a poster should be the cover the album's tracks agree on; a split "
            "album needs a reviewer, not a vote."
        ),
        example=(
            "Twelve covered tracks embed one cover nine times and another three times: both "
            "choices upload the nine-track cover. With five, four and three, Strict majority "
            "holds the album `covers_disagree` and The most common cover uploads the five-track "
            "cover. Every cover is reviewed before it is uploaded: the repair preview lists the "
            "chosen cover (source file, SHA-256, size, votes) before the execute."
        ),
        interactions=(
            "Read by the Plex poster check and Plex posters repair preview; the preview's "
            "confirmation binds the albums, their covers' digests and the two upload "
            "settings, and the execute verifies each upload under Plex check: poster size."
        ),
        when_to_change=(
            "Choose The most common cover when albums mix a few odd covers and a reviewer accepts "
            "the most common one."
        ),
        safety=(
            "Only the files' own covers are uploaded, never a provider image; the repair is "
            "journaled and Plex posters repair undo selects Plex's former poster where Plex "
            "still lists it."
        ),
    ),
    "plex_poster_misidentified_check": SettingDetails(
        decides=(
            "How the Plex poster check and Finding misidentified albums classify an album "
            "whose Plex poster is missing and whose files embed no cover: `misidentified` "
            "(routed to Deep Research on its paths) or `no_embedded_cover`."
        ),
        options=(
            choice(
                "folder_and_placeholders",
                "Folder and placeholder tags · Recommended",
                "`misidentified` when the folder's artist is not an artist the tags name, or the "
                "tags are placeholders ('[Unknown Album]', the title 'title').",
            ),
            choice(
                "placeholders_only",
                "Placeholder tags only",
                "`misidentified` only for placeholder tags; a folder naming another artist is "
                "not weighed.",
            ),
            choice("off", "Off", "Every such album is listed `no_embedded_cover`."),
        ),
        default=(
            "Folder and placeholder tags: an album without any cover in another artist's folder "
            "is most often a wrongly tagged file, which research can fix and a poster cannot."
        ),
        example=(
            "Albums with no poster and no embedded cover are often wrongly tagged: "
            "'[Unknown Album]' by one act in another act's folder, the title 'title' by a duo, "
            "one band's track in another band's folder, Ana Rivera in an Ana Riviera folder "
            "(names that are only similar never agree)."
        ),
        interactions=(
            "Only for albums without an embedded cover (a covered album follows Plex poster "
            "repair: cover choice); the next step is Deep Research on the paths, whose "
            "proposals go through review. The folder's artist is never one of the Library "
            "container folders."
        ),
        when_to_change=(
            "Choose Placeholder tags only when folders do not follow artists (a compilation or "
            "backup tree), or Off to list them all alike."
        ),
        safety=(
            "Read-only: nothing is retagged, moved or uploaded; research proposes and a reviewer "
            "approves."
        ),
    ),
    "library_container_folders": SettingDetails(
        decides=(
            "With Inbox listed, the misidentified-album check no longer reads Inbox as the artist "
            "of X:\\Audio\\Inbox\\Glasshouse, so an album tagged Juniper Vale is not reported for "
            "a folder artist its tags do not name. The misidentified-album check takes the folder "
            "above an album folder as the album's artist; a container folder ends that search, so "
            "an album sitting directly in one is not compared with a folder artist. Deep "
            "Research's live-show evidence takes a show's act from its folders the same way."
        ),
        options=(
            level(
                "Music, My Music, Unsorted, Downloads, Backups (default)",
                "Five generic names for the folders many libraries keep above their artists.",
            ),
            level(
                "Folder names",
                "Comma- or semicolon-separated folder names (never paths), 1-120 characters "
                "each, each named once, at most 32; compared ignoring case, accents and "
                "punctuation.",
            ),
            level(
                "Empty",
                "No listed container: only a personal collection folder such as 'Alex's Music' "
                "(one person's copy of a library), which always counts, ends the search.",
            ),
        ),
        default=(
            "Music, My Music, Unsorted, Downloads, Backups: generic names many "
            "libraries use for the folders above their artists. Add your own bucket folders, "
            "such as the folder your downloads or device backups land in."
        ),
        example=(
            "A library keeps loose albums in X:\\Audio\\Inbox\\Glasshouse. With Inbox not "
            "listed, the check reads Inbox as the album's artist, and an album tagged Juniper "
            "Vale is reported as a folder artist the tags do not name. With Inbox added, the "
            "album is compared with nothing above it, and only its placeholder tags, if any, "
            "make it misidentified."
        ),
        interactions=(
            "Read by Plex poster audit: misidentified albums (Plex poster audit: "
            "misidentified albums, under its folder rule only) and by the live-show evidence "
            "of Deep Research (Live Music Archive). An album folder named 'Artist - Album' "
            "still names its artist inside a container folder."
        ),
        when_to_change=(
            "Add a folder when the poster audit names it as an artist, for example a Downloads, "
            "Inbox or device-backup folder that holds albums directly."
        ),
        safety=(
            "Read-only: it only decides which folders are compared with tags. Nothing is "
            "retagged, moved or uploaded, and research still proposes and a reviewer approves."
        ),
    ),
    "plex_regroup_shared_containers": SettingDetails(
        decides=(
            "What `plex.regroup` (and the post-scan sweep's regroup) does with a Plex album "
            "container it would merge that also holds tracks the album does not own (another "
            "album's or another act's)."
        ),
        options=(
            choice(
                "move_tracks",
                "Move the album's tracks · Recommended",
                "The container is never merged or renamed: each of the album's tracks in it "
                "is moved on its own to the album its tags name (`reasons` "
                "`shared_container`, bound into the confirmation, journaled, moved back by "
                "Undo Plex regrouping); tracks already in their album stay "
                "(`kept_in_shared_container`).",
            ),
            choice(
                "refuse",
                "Refuse",
                "The album is refused `shared_container` and the container is fixed by hand.",
            ),
        ),
        default=(
            "Move the album's tracks: one mixed container would block the whole album's regroup, "
            "and moving its tracks one by one leaves the other tracks where they are."
        ),
        example=(
            "'Wanted! The Outlaws' keeps two albums in one folder (the 1976 original and the 2019 "
            "Expanded Edition) and sits in four Plex containers, one mixing both albums and tracks "
            "of another act. Refuse leaves that to a hand fix (a `plex.check.resync` of its "
            "`album_split` tracks); Move the album's tracks moves each of its tracks out of the "
            "mixed container to the album its tags name."
        ),
        interactions=(
            "Read by Plex regroup preview and wherever the regroup runs after a sync (Plex "
            "regroup after writes set to Regroup, the post-scan sweep); the moves are made "
            "and undone like those of Plex regroup: tags Plex ignored."
        ),
        when_to_change="Choose Refuse to fix shared containers by hand.",
        safety=(
            "Only Plex's metadata is edited (album and album artist); no media file is touched, "
            "and every move is journaled and undoable."
        ),
    ),
    "plex_database_backup_fallback": SettingDetails(
        decides=(
            "Where `plex_health` (in System status and Plex status) reads Plex's scheduled "
            "database backups when Plex database folder is not set or not reachable from this "
            "computer."
        ),
        options=(
            choice(
                "plex_logs",
                "From Plex's logs · Recommended",
                "The backup task's runs are read from Plex's own log download (`GET "
                "/diagnostics/logs`, what Plex Web's Download Logs fetches, read-only) and its "
                "scheduled tasks (`GET /butler`): `ok`, `failing`, `stale`, `none` or `unknown`; "
                "every returned log line is redacted.",
            ),
            choice(
                "off",
                "Off",
                "Without a reachable folder the backups are `not_configured` (or the folder "
                "check's `unreachable`).",
            ),
        ),
        default=(
            "From Plex's logs: a Plex on a NAS whose Databases folder is no Windows share still "
            "has its backups checked, through Plex's own API and token."
        ),
        example=(
            "Plex runs on a QNAP NAS whose Databases folder is no Windows share, and no SSH is "
            "used. With Off the check says `not_configured` even while the last two scheduled "
            "backups are 0-byte '-tmp' files; from Plex's logs it reports them `failing` and "
            "names the last good backup."
        ),
        interactions=(
            "Only while Plex database backups is not `off` and the Plex integration is on; "
            "read at most once per Plex database backups: log reads; `stale` follows Plex "
            "database backups: maximum age. The patterns were checked against a real server's "
            "log of a successful backup (`patterns_verified`: true); a failed copy is "
            "recognised by its non-zero result code, an error line or failure wording."
        ),
        when_to_change=(
            "Choose Off when the Plex token is not the token of the server's admin account (the "
            "log download needs it) or another tool watches Plex's backups."
        ),
        safety=(
            "Read-only: the logs and the task list are only read, tokens in the returned lines "
            "are redacted, and nothing on the server is changed."
        ),
    ),
    "plex_database_backup_log_hours": SettingDetails(
        decides=(
            "At the default 12, a failed Plex backup that leaves a 0-byte '-tmp' file shows within "
            "half a day however often system status is asked, while the logs are fetched at most "
            "twice a day."
        ),
        options=(
            level("1-11", "Fresher answers, more log downloads."),
            level("12 (default)", "At most twice a day."),
            level("13-168", "Down to once a week."),
        ),
        default=(
            "12 hours: Plex backs up every three days by default, so a failed run shows within "
            "half a day while the logs are fetched at most twice a day."
        ),
        example=(
            "A scheduled Plex backup fails and leaves a 0-byte '-tmp' file; at 12 hours the "
            "failure shows within half a day, however often system status is asked, and the logs "
            "are downloaded at most twice a day."
        ),
        interactions=(
            "Read with Plex database backups: from Plex's logs; Plex health check times the "
            "health probe itself, which reuses the logs' answer until it is older than this."
        ),
        when_to_change=(
            "Lower it right after fixing Plex's backups to see the next run sooner; raise it to "
            "fetch the logs less often."
        ),
        safety="Read-only: only how often the logs are read changes; nothing is written.",
    ),
    "riff_wrapped_mp3_repair": SettingDetails(
        decides=(
            "An .mp3 whose MPEG frames sit in a RIFF wrapper, which ffmpeg refuses and Full Auto "
            "holds, is offered a byte-for-byte remux into a plain MP3, previewed and confirmed, "
            "with the original kept in recovery."
        ),
        options=(
            choice(
                "offer",
                "Offer the lossless remux · Recommended",
                "The MPEG frames are copied byte for byte into a plain MP3 (no re-encode) "
                "with the file's tags, checked (the same frames and duration, a clean ffmpeg "
                "decode), the original moved to managed recovery, every step journaled; RIFF "
                "wrapped MP3 undo puts the original back. A preview, a confirmation and an "
                "execute, never automatic.",
            ),
            choice(
                "off",
                "Off",
                "The files are listed with their layout and no offer; a preview marks them "
                "`report`.",
            ),
        ),
        default=(
            "Offer the lossless remux: the audio is an intact MP3 stream that only its container "
            "hides from ffmpeg and Full Auto."
        ),
        example=(
            "'Scorpians - Rock You Like A Hurricane.mp3' (by Scorpions) has an ID3 tag before the "
            "RIFF header: ffmpeg refuses it ('invalid start code ID3 in RIFF header'), Mutagen "
            "reads a 253 s MP3 stream, Full Auto holds it `source_recovery_required`, and the "
            "backup copies hold the same bytes. The remux makes it a plain MP3 of the same "
            "frames."
        ),
        interactions=(
            "The damaged-sources list names a file's container only under Damaged sources: "
            "real container set to Read the container, so its offer needs it; RIFF wrapped "
            "MP3 candidates reads the files itself. After the repair the file is scanned, "
            "audited and fingerprinted again."
        ),
        when_to_change=(
            "Choose Off to keep such files as they are or to repair them with another tool."
        ),
        safety=(
            "Nothing is deleted: the original stays in managed recovery (byte-verified) after the "
            "repair and the MP3 after an Undo; a failed check changes nothing."
        ),
    ),
    "joint_credit_non_act_tails": SettingDetails(
        decides=(
            "Whether a joint-looking album artist whose later part is a possessive or generic "
            "tail names one act or two, in Plex check's joint-credit diagnosis and joint "
            "credit IDs check / preview. A tail starts with His, Her or Their, or is only "
            "Orchestra, Gang, Chorus, Choir, Strings, Family, Friends, Company, Others or "
            "Guests (a leading The aside); never Band, 'the Family Stone' or a named "
            "orchestra."
        ),
        options=(
            choice(
                "not_acts",
                "Not acts · Recommended",
                "The tail stays with the act before it: 'Percy Faith and His Orchestra' is one "
                "act and the file `single_act` (`single_act_reason` `non_act_tail`) whatever its "
                "ids; nothing is diagnosed or offered.",
            ),
            choice(
                "split",
                "Split them as acts",
                "The tail counts as an act of its own, so a file with one id is "
                "`id_names_one_member`.",
            ),
        ),
        default=(
            "Not acts: 'His Orchestra' or 'Family' is the leader's band, not a second act whose "
            "MusicBrainz id the file lacks."
        ),
        example=(
            "'Percy Faith and His Orchestra', 'Willie Nelson & Family' and 'Mickey Mouse And The "
            "Gang' are one act each: Not acts calls their files `single_act`, while Split them as "
            "acts reports a file with one id as `id_names_one_member`."
        ),
        interactions=(
            "Read wherever joint credits are split (Plex check: joint credits' ids, the audit "
            "and the preview); applied before Joint credits: single-artist check, which "
            "handles groups MusicBrainz holds as one artist."
        ),
        when_to_change="Choose Split them as acts to list such credits as joint credits.",
        safety=(
            "Read-only in the check and the audit; an id rewrite still needs its own preview and "
            "confirmation."
        ),
    ),
    "joint_credit_single_artist_check": SettingDetails(
        decides=(
            "A cached artist search for the whole credit, its featured guest left out, lets Plex "
            "check and the joint-credit audit treat 'Prince and The Revolution' as one act while "
            "genuine pairs stay diagnosed. Either the artist's name or an alias may match, and the "
            "search runs before a credit is called joint, in the joint-credit preview as well."
        ),
        options=(
            choice(
                "artist_search",
                "Search MusicBrainz artists · Recommended",
                "When the stored id is that artist the file is `single_act` (`single_act_reason` "
                "`musicbrainz_artist_name` or `musicbrainz_artist_alias`), with or without a "
                "release or recording id; when it is another artist the diagnosis stays and names "
                "`whole_credit_artist` (likely the right id). `single_artist_check` says what the "
                "search found.",
            ),
            choice(
                "off",
                "Off",
                "No search: only the stored id's own MusicBrainz name tells a single act.",
            ),
        ),
        default=(
            "Search MusicBrainz artists: many groups are one MusicBrainz artist under a joined "
            "name, and splitting them asks for members' ids that do not exist."
        ),
        example=(
            "'Prince and The Revolution', 'Neil Young & Crazy Horse' and 'Gloria Estefan and "
            "Miami Sound Machine' are one artist each; genuine joint credits stay diagnosed (Paul "
            "McCartney & Stevie Wonder, The Velvet Underground & Nico)."
        ),
        interactions=(
            "Online lookups follow Joint credits: members' ids (cached only, or cached then a "
            "lookup) and the per-call online-lookup bound; Joint credits: non-act tails is "
            "applied first."
        ),
        when_to_change="Choose Off when MusicBrainz cannot be asked and nothing is cached.",
        safety=(
            "Read-only: the search reads cached answers or MusicBrainz; nothing is rewritten "
            "without a preview and a confirmation."
        ),
    ),
}

__all__ = ["DETAILS"]
