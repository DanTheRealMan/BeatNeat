"""Explanations of Settings > Integrations (Plex): the Plex check, its re-sync and the rules that
keep Various Artists albums together in Plex."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_READ_ONLY = (
    "Plex check, the Plex folder check and the misfiled-tracks check never write a file, the "
    "database's records or Plex; only confirmed Plex resync changes Plex, through the "
    "existing Plex sync with its own preview and confirmation, and it never writes media."
)

DETAILS: dict[str, SettingDetails] = {
    "plex_check_leading_album_article": SettingDetails(
        decides="Whether Plex check accepts a leading article omitted by a matched album's agent.",
        options=(
            on("Treat the album title as settled when a, an or the is the only difference."),
            off("Compare the agent's title with the file's title including its leading article."),
        ),
        default="On. The agent may drop a leading article while keeping the same album.",
        interactions="Applies to album titles of online agent matches in Plex check.",
        when_to_change="Turn it off when you want all leading album articles to match exactly.",
        safety="The read-only check still shows other title and artist differences.",
        example=(
            "A matched Plex album is titled Coastlines and the file is tagged The Coastlines. "
            "With this on, a leading article alone counts as settled."
        ),
    ),
    "plex_check_artwork": SettingDetails(
        decides=(
            "When on, the check catches the wrong posters album changes often leave, which tags "
            "alone miss; when off, only title, artists, album, date and a poster's presence are "
            "compared, reading no image. The comparison is by perceptual hash (the same image "
            "resized or re-encoded still matches, a folder image Plex took instead is named "
            "`folder_art_override`), with the remote fingerprints the Plex sync caches. A "
            "different poster makes the file `different` with the field `artwork`."
        ),
        options=(
            on(
                "Each matched file's embedded cover and Plex's poster are compared; the item "
                "reports `artwork_content_status` (`same_image`, `different_image`, "
                "`folder_art_override`, `presence_only`; `other_album_cover` for a file with "
                "another cover than its album).",
            ),
            off(
                "Only the tags are compared (title, artist, album artist, album, date) and the "
                "poster's presence; a check of thousands of files reads no image.",
            ),
        ),
        default=(
            "On: a wrong poster is the most common difference Plex shows after album changes, "
            "and many tracks then differ in their artwork only, which a check of the tags "
            "alone misses."
        ),
        interactions=(
            "A request may pass `verify_artwork` to override it for one check. The re-sync "
            "(confirmed Plex resync) uploads the embedded cover for a `different` poster "
            "through Plex sync, as Plex sync always does."
        ),
        when_to_change=(
            "Turn it off for a quick check of tags only, for example right after a tags-only "
            "Plex sync of a large selection."
        ),
        safety=_READ_ONLY,
        example=(
            "When the file and Plex use visibly different cover designs, the check can flag the "
            "poster for a closer look."
        ),
    ),
    "plex_check_follow_renames": SettingDetails(
        decides=(
            "What Plex check does with a requested path that is no Library file now. A Full "
            "Auto rename or move keeps the file's Library record and records the path it left "
            "(its path history); the check then checks the file at its new path, reports "
            "`followed` and, from the request's `rating_keys` or the tool's identity cache, "
            "the item's earlier rating key (`rating_key_before`, `rekeyed`)."
        ),
        options=(
            on(
                "A former path is followed to the file it became (`followed` true) and that "
                "file is checked; Plex's new item for the renamed file is found by its exact "
                "path, never by a title search.",
            ),
            off(
                "Only current Library paths are checked; a former path is reported "
                "`not_in_inventory` with the hint paths resolve.",
            ),
        ),
        default=(
            "On: a tranche selection names the paths from before Full Auto renamed the files, "
            "and most renamed files get a new Plex rating key, which would otherwise have to be "
            "found by title."
        ),
        interactions=(
            "Uses the path history the writes record (paths resolve reads the same); the Plex "
            "path-identity cache supplies `rating_key_before` when the request names none."
        ),
        when_to_change=(
            "Turn it off to check exactly the named current paths, for example when a former "
            "path is now another file that should not be checked."
        ),
        safety=_READ_ONLY,
        example=(
            "If a check is given yesterday's path, this option can use recorded rename history "
            "to find the current inventory file."
        ),
    ),
    "plex_check_va_originals_correct": SettingDetails(
        decides=(
            "When on, a song first released on a soundtrack or compilation that Plex lists under "
            "Various Artists counts as synchronized when its other fields agree; when off, each is "
            "listed as misfiled for review. A track whose album artist tag names a real artist (a "
            "composer's soundtrack under the one-composer soundtrack rule, Film soundtrack by one "
            "composer) is misfiled under Various Artists whatever the value."
        ),
        options=(
            on(
                "Such a track under Plex's Various Artists is correct (misfile reason "
                "`va_original`) and is `synchronized` when its other fields agree.",
            ),
            off(
                "Such a track is reported `misfiled` (reason "
                "`va_original_under_various_artists`) for a reviewer, so every track still "
                "under Various Artists is listed.",
            ),
        ),
        default=(
            "On: most Various Artists-tagged tracks a check finds under Various Artists are "
            "correct Various Artists originals (songs first released on a soundtrack such as "
            "Phineas and Ferb's), and reporting each would be a needless review."
        ),
        interactions=(
            "Read by Plex check and the misfiled-tracks check; the decision itself is "
            "research's (the album-choice rules), and Plex sync files such tracks under "
            "Various Artists either way."
        ),
        when_to_change=(
            "Turn it off to review every Various Artists original once, for example after a "
            "change of the album-choice rules."
        ),
        safety=_READ_ONLY,
        example=(
            "A song's first release was the soundtrack Harbor Lights. A verified Various "
            "Artists credit counts as correct for that Plex album."
        ),
    ),
    "plex_check_misfile_similarity": SettingDetails(
        decides=(
            "When two artist names are one act for the misfile rule of Plex check and the "
            "misfiled-tracks check: a track is misfiled when Plex lists it under an artist "
            "that is related to neither its artist nor its album artist tag. Names are "
            "related when the artist-name identity agrees (case, punctuation, '&' and 'and', "
            "a leading 'The' folded), when one folded name contains the other, or when they "
            "are at least this similar."
        ),
        options=(
            level(
                "30-99 %",
                "Close spellings count as one act ('Brandy & Monica' and 'Brandy and Monica'; "
                "'Jon Secada' and 'John Secada' at 60 %); a lower value accepts more.",
            ),
            level(
                "100 %",
                "Only equal names, the identity's folding and containment count; every other "
                "spelling is a misfile.",
            ),
        ),
        default=(
            "60 %: it finds the real misfiles (an agent match 'C l i m a t e' for Mark-Almond) "
            "without flagging Plex's spelling variants of one act."
        ),
        interactions=(
            "Various Artists is related only to Various Artists. The Plex artist repair "
            "(`plex.artists.*`) has its own identity rules and is not affected."
        ),
        when_to_change=(
            "Raise it when distinct acts with similar names are not reported; lower it when "
            "spelling variants of one act are reported as misfiled."
        ),
        safety=_READ_ONLY,
        example=(
            "Two spellings of Alder Lane differ only in a few characters. The similarity check "
            "can help distinguish a related spelling from a different act."
        ),
    ),
    "plex_check_album_siblings": SettingDetails(
        decides=(
            "When on, checking only the first song of Coastlines can still reveal a split held by "
            "the album's other files, though each folder query costs 3-5 s on a large library. A "
            "split is one folder's album, by its folder, album tag and album artist, held by two "
            "or more Plex album containers. The checked tracks are always compared with each "
            "other; on, the Plex tracks of every checked folder are read too (one folder query "
            "each, at most 256 folders)."
        ),
        options=(
            on(
                "A split with tracks the check was not given is found too (the folder's other "
                "tracks join the comparison); each folder costs Plex one query.",
            ),
            off(
                "Only the checked tracks are compared; a split shows when two of them are in "
                "different containers.",
            ),
        ),
        default=(
            "Off: a tranche checks whole albums, and every folder query costs Plex a pass over "
            "its media parts (3-5 s on a large library)."
        ),
        interactions=(
            "A split Plex sync made itself is merged by the sync (Album containers a sync "
            "split); older splits are listed for Plex album duplicates check and Plex album "
            "duplicates consolidate preview."
        ),
        when_to_change=(
            "Turn it on to check a few folders thoroughly, for example after a partial write of "
            "an album."
        ),
        safety=_READ_ONLY,
        example=(
            "You check track 1 of Coastlines. With this on, Plex tracks for the album's other "
            "files in that folder can reveal a split."
        ),
    ),
    "plex_check_resync_batch_size": SettingDetails(
        decides=(
            "The default 256 is a size Plex indexes reliably; smaller batches finish sooner and "
            "fail smaller, and the bulk restore's Plex re-sync uses the same size. The batches are "
            "whole folders (a folder is never split, a larger one is a batch of its own); each "
            "batch is one Plex sync preview and execute, so its targeted scans and album-split "
            "merges see whole albums."
        ),
        options=(
            level("1-1,000 files", "Smaller batches finish sooner and fail smaller."),
            level(
                "256 files (default)",
                "Several whole albums per batch, a size Plex indexes reliably.",
            ),
        ),
        default=(
            "256 files: a batch size Plex indexes reliably, large enough to hold several whole "
            "albums in one sync."
        ),
        interactions=(
            "Paced by Plex re-sync pause; bounded by Plex re-sync at most; the bulk restore's "
            "Plex re-sync uses it too."
        ),
        when_to_change=(
            "Lower it when Plex is slow to index a batch (a NAS under load); raise it for many "
            "small folders."
        ),
        safety=_READ_ONLY,
        example=(
            "With a 256-file target, a single folder of 300 affected tracks is handled as one "
            "batch so its tracks stay together."
        ),
    ),
    "plex_check_resync_pause_seconds": SettingDetails(
        decides=(
            "Each wait gives Plex a quiet moment for background analysis after a sync's own "
            "scans, in the Plex check's re-sync and the bulk restore's alike; at 0 the next sync "
            "follows straight on. A cancel or pause ends the wait at once."
        ),
        options=(
            level("0 s", "No pause: the next batch starts when the previous sync returned."),
            level("1-900 s", "The wait between batches (the run is paused, not busy)."),
        ),
        default=(
            "30 s: each Plex sync already waits for its own scans; the pause leaves Plex a "
            "quiet moment for its background analysis."
        ),
        interactions=(
            "Used by confirmed Plex resync and by the bulk restore's Plex re-sync (Restore: "
            "Plex re-sync)."
        ),
        when_to_change="Raise it when Plex falls behind; lower it for a fast, idle server.",
        safety=_READ_ONLY,
        example=(
            "Set a 30-second pause to give Plex time to index a finished batch before the next "
            "scan starts."
        ),
    ),
    "plex_check_resync_max_paths": SettingDetails(
        decides=(
            "Files past the bound stay listed by the check for the next re-sync, and the default "
            "5,000, about twenty batches of 256, keeps one run within an evening."
        ),
        options=(
            level("1-100,000 files", "A bound on one re-sync run."),
            level("5,000 files (default)", "About twenty batches of 256."),
        ),
        default=(
            "5,000 files: a bound that keeps one re-sync within an evening; larger "
            "selections are re-synced in several runs."
        ),
        interactions="Batched by Plex re-sync batch.",
        when_to_change="Raise it to re-sync a whole library section in one run.",
        safety=_READ_ONLY,
        example=(
            "With a 100-file preview cap and 120 findings, the check can leave 20 for a later "
            "resync preview."
        ),
    ),
    "plex_check_resync_not_in_plex": SettingDetails(
        decides=(
            "Whether a re-sync preview without `statuses` also selects files Plex does not "
            "list (`not_in_plex`). For them Plex sync first asks Plex to scan exactly their "
            "folders, then synchronizes the items Plex adds."
        ),
        options=(
            on(
                "The default statuses are `different`, `misfiled` and `not_in_plex`.",
            ),
            off(
                "The default statuses are `different` and `misfiled`; missing files are left "
                "for the Plex folder check unless the request names `not_in_plex`.",
            ),
        ),
        default=("On: after renames a targeted scan of the folder adds most missing files."),
        interactions=(
            "A folder whose files Plex never adds back is diagnosed by the Plex folder check "
            "(`not_in_plex_folders` in the check's result)."
        ),
        when_to_change=(
            "Turn it off when a folder Plex does not index would be scanned again and again."
        ),
        safety=_READ_ONLY,
        example=(
            "A known Library file has no Plex item yet. With this on, a general resync preview "
            "can include a scan of its exact folder."
        ),
    ),
    "plex_check_resync_verify": SettingDetails(
        decides=(
            "Plex is eventually consistent, so the second pass after the last batch names each "
            "path that still differs, a track's album for example, using the Plex check's own "
            "settings."
        ),
        options=(
            on("The files are checked again; `remaining_paths` names what still differs."),
            off("The re-sync ends after its last batch; run Plex check yourself."),
        ),
        default=(
            "On: Plex is eventually consistent, so a second check after the last batch shows "
            "what the re-sync has not fixed yet."
        ),
        interactions="The re-check uses the Plex check's own settings.",
        when_to_change="Turn it off to save the second pass when a check follows anyway.",
        safety=_READ_ONLY,
        example=(
            "After the last batch, resync can run the Plex check again and list a track whose "
            "album still differs."
        ),
        row_only=True,
    ),
    "plex_various_artists_split_repair_scope": SettingDetails(
        decides=(
            "Under the default, an undecided Various Artists tag leaves its track where Plex has "
            "it, reported as needing research and never picked by the repair, whereas the other "
            "choice regroups those tracks too. Raw compilation tags, often from rips of a hits "
            "collection, are no decision: such tracks often belong to artists and original albums "
            "that should not fall under the Various Artists grouping. A track's Various Artists "
            "album artist is decided when BeatNeat wrote it (its applied proposal or a "
            "reviewer's own values name Various Artists), research made the song a Various Artists "
            'original, a reviewer verified the tags ("Verified correct as is"), or its album is a '
            "convention album (Plex check: convention albums). Read by the split audit and repair, "
            "Plex check and the misfiled-tracks check, "
            "the Plex artist repair and every Plex sync (the post-write syncs of Full Auto, Review "
            "writes, duplicates removals, tranche jobs and the artist-name unification)."
        ),
        options=(
            choice(
                "decided_only",
                "Decided Various Artists tags only · Recommended",
                "An undecided Various Artists-tagged track is left where Plex has it: the "
                "audit reports it under needs_research with its counts, units and album "
                "titles (and a Deep Research next step), the repair's preview never selects "
                "it, the check calls it va_needs_research (not re-synchronized), and a sync "
                "expects the album artist Plex shows (a file Plex has not listed yet: the "
                "track artist).",
            ),
            choice(
                "all",
                "Every Various Artists-tagged track",
                "Every track tagged Various Artists (or flagged a compilation without an album "
                "artist) is filed under Various Artists by the repair and every sync, whether "
                "or not its tags were decided.",
            ),
        ),
        default=(
            "Decided Various Artists tags only: an undecided Various Artists tag needs "
            "research, not regrouping, because the track often belongs to an artist's own "
            "original album."
        ),
        example=(
            '"The Best Of Jukebox Rock" (1957): the folder\'s tracks BeatNeat wrote with album '
            "artist Various Artists are repaired into one album under Various Artists; a "
            '"Billboard Hot 100 Singles 1962" folder ripped with raw compilation tags and never '
            "researched is listed under needs research and its tracks stay under their artists "
            "until research decides each one's original album."
        ),
        interactions=(
            "Applies only while Various Artists albums (Plex check: Various Artists albums) "
            "is `enforce`. The scope and the convention albums are bound into the repair's "
            "confirmation and its audit snapshot. Research decides a track's album (Deep "
            "Research); once written, its tags are decided."
        ),
        when_to_change=(
            "Choose Every Various Artists-tagged track when your raw compilation tags are "
            "correct and you want every such album grouped at once."
        ),
        safety=(
            "Media files are never written; the repair is previewed, confirmation-gated and "
            "journaled per track; a sync only changes Plex's fields."
        ),
    ),
    "plex_various_artists_convention_albums": SettingDetails(
        decides=(
            "While the split-repair scope accepts only decided tags, a listed album's tracks are "
            "repaired under Various Artists although research never decided them, and another "
            "comedy album stays split unless named. Compared by the album tag, case and spacing "
            "aside."
        ),
        options=(
            level(
                "Comedy, Test Tones (default)",
                "Two convention albums: one of comedy tracks and one of test tones.",
            ),
            level(
                "One title per line",
                "1-120 characters each, each named once, at most 64.",
            ),
            level("Empty", "No convention album: only written, researched or verified tags."),
        ),
        default=(
            "Comedy, Test Tones: two albums that gather many acts' comedy tracks and test tones "
            "under Various Artists by convention; research never decides their tags, so "
            "without this list the repair would leave them split."
        ),
        example=(
            'The files of a "Comedy" album and a "Test Tones" album (album artist Various '
            "Artists by convention, each track by another act) are repaired under Various "
            "Artists although research never decided them; another album of comedy tracks is "
            "not, unless its title is named here."
        ),
        interactions=(
            "Read only under the decided_only scope while Various Artists albums (Plex check: "
            "Various Artists albums) is `enforce`; bound into the repair's confirmation."
        ),
        when_to_change="Add an album your library files under Various Artists by convention.",
        safety=(
            "Media files are never written; the repair is previewed, confirmation-gated and "
            "journaled per track."
        ),
    ),
    "plex_various_artists_tag_authority": SettingDetails(
        decides=(
            "Who owns a Various Artists album in Plex. A file belongs to a Various Artists "
            "album when its album-artist tag is Various Artists in any language (Various "
            "Artists, VA, Various, Vários artistas, Verschiedene Interpreten ...) or, without "
            "an album-artist tag, when its compilation flag is set (ID3 TCMP, MP4 cpil, "
            "Vorbis COMPILATION, WMA IsCompilation). Read by Plex sync (the album artist it "
            "expects and sets, so every post-write sync of Full Auto, Review writes, "
            "duplicate removals, the tranche jobs and the artist-name unification too), Plex "
            "check and the misfiled-tracks check (status and reason `va_split`), the Plex "
            "artist repair's expected album artist, and `plex.various_artists_splits.*`, on "
            "every interface (desktop, CLI, HTTP API, MCP); the settings update saves it."
        ),
        options=(
            choice(
                "enforce",
                "Keep them under Various Artists",
                "Such a file is filed under Various Artists: a sync that finds it under its "
                "track artist (or any other artist) sets Plex's album artist to Various Artists "
                "(locked, as every sync edit), then merges the folder's album containers (one "
                "folder's Various Artists tags prove them one album) and the empty containers "
                "the tracks left. The check reports a track under another artist as `va_split`, "
                "and `plex.various_artists_splits.repair` repairs the library in paced batches. "
                "A Plex Various Artists item in any language counts as Various Artists.",
            ),
            choice(
                "allow_track_artist",
                "Let the track artist own them",
                "Plex sync files a Various Artists album's track under its track artist (a "
                "Various Artists original by decision stays under Various Artists), so each "
                "track artist shows a same-named album; the check calls that synchronized and "
                "the repair is refused.",
            ),
        ),
        default=(
            "Keep them under Various Artists: a Various Artists album, Various Artists originals "
            "included, stays together under Various Artists in Plex; filed under the track "
            "artists, one compilation shows up as many separate albums with the same name and "
            "cover."
        ),
        example=(
            "X:\\Audio\\Compilations\\The Best Of Jukebox Rock\\15 Jodie Sands - With All My "
            "Heart.mp3 is tagged album artist Various Artists, album 'The Best Of Jukebox Rock'. "
            "Plex shows it as an album by Jodie Sands, and the folder's other tracks in "
            "same-named albums under Guy Mitchell, The Del-Vikings and others, beside the Various "
            "Artists album of that title. With Keep them under Various Artists the check reports "
            "each of them `va_split`, and the repair files them under Various Artists and merges "
            "them into the Various Artists album. With Let the track artist own them they stay "
            "as they are."
        ),
        interactions=(
            "Plex check: Various Artists originals still decides a Various Artists original "
            "under Various Artists. Various Artists items merges a new Various Artists artist "
            "item a sync leaves into the library's one. Album containers a sync split off "
            "reports the folder's containers instead of merging them. An album-artist tag "
            "that names an act (a composer's soundtrack under the one-composer soundtrack "
            "rule, Film soundtrack by one composer) is that act's album whatever the "
            "compilation flag says. The repair is paced by Plex re-sync batch and pause (Plex "
            "re-sync batch, Plex re-sync pause)."
        ),
        when_to_change=(
            "Choose Let the track artist own them only if you want each compilation track listed "
            "under its own act in Plex; the Various Artists albums then split again at their "
            "next sync."
        ),
        safety=(
            "Media files are never written: only Plex's album artist and album fields change, "
            "through the existing Plex sync with its preview and confirmation, and every "
            "album merge is journaled before Plex's request and verified (not undone by the "
            "tool; the journal keeps every container). The repair journals each track and is "
            "confirmation-gated."
        ),
    ),
}
