"""Explanations of Settings > Naming: paths, file names, the original-album policy, credits."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "path_update_mode": SettingDetails(
        decides=(
            "Whether a write may also rename and move the file. Settings > Tags and names "
            "sets it through the Advanced mode list (and the Ready-made patterns list beside "
            "it): Keep current path and filename stores `keep_current`; each ready-made "
            "pattern and Custom template stores `standardized` and puts its pattern "
            "into Path template. Every write that can rename reads it: Review Apply (single "
            "and bulk), Full Auto Process, the standalone Rename (rename preview and "
            "confirmation) and the artist-name unification. The desktop, CLI, HTTP API and "
            "MCP read the same saved setting; a Full Auto request may override it."
        ),
        options=(
            choice(
                "standardized",
                "A naming preset or Custom template",
                "A write renders the file's path from Path template and the values it writes, so a "
                "corrected title, artist or album renames the file in the same transaction and "
                "preview. A flat template renames inside the current folder; a template with "
                "folders moves the file below its library root. Full Auto also renames a completed "
                "track whose tags and artwork already match. A filename locked in Review or kept "
                "by a Keep current filename decision keeps its name; only the template's folders "
                "are rendered around it.",
            ),
            choice(
                "keep_current",
                "Keep current path and filename (tags/artwork only)",
                "Writes change tags and artwork only: Review Apply, Full Auto and the artist-name "
                "unification keep each file's folder and name. The one exception is a name that "
                'starts with ".", which a NAS and Plex hide: a write gives it its visible '
                "spelling (the dot written as a one-dot leader). The standalone Rename is refused "
                "(the desktop asks you to choose a naming format first), and Full Auto reports "
                '"Filename retained by policy".',
            ),
        ),
        default=(
            "Standardized, with the default preset `Album Artist/Album/Disc-Track - Title` (each "
            "file keeps its own extension): file names follow the tags BeatNeat writes, and "
            "every rename is shown in the preview before anything changes."
        ),
        interactions=(
            "Under `standardized` the name comes from Path template, Single-disc numbering, "
            "Longest file name (Longest file name, Longest file name (bytes)) and Full path "
            "limit; under Keep current path the template stays saved, unused, for when you "
            "switch back. The mode is bound into the Full Auto preview, so changing it "
            "invalidates a pending confirmation ID. A rename gives the file a new Plex item; "
            "Playlists carries its playlist entries."
        ),
        when_to_change=(
            "Choose Keep current path when your folders and names are curated by hand or by "
            "another tool and only the tags should change; choose a preset when BeatNeat should "
            "keep names in step with the corrected tags."
        ),
        safety=(
            "Whatever the mode, a rename is part of the write's exact preview and confirmation, "
            "with a verified backup, the write transaction and Undo, which restores the previous "
            "path. An occupied destination is never overwritten: the rename is skipped "
            "(`skipped_occupied_destination`) and the tags are still written at the current path."
        ),
        example=(
            "With Keep current path and filename, changing the title tag from Coast to North "
            "Coast leaves the existing file name in place."
        ),
    ),
    "naming_template": SettingDetails(
        decides=(
            "With the default, track 3 on disc 1 of Coastlines by Alder becomes "
            "Alder/Coastlines/01-03 - Low Tide.mp3, and a template without folders renames each "
            "file in its current folder. It is read whenever Advanced mode is `standardized`: by "
            "Review Apply (single and bulk), Full Auto Process, the standalone Rename and the "
            "artist-name unification; the duplicate-copies audit uses the name it renders as a "
            "late tie-break between copies. The desktop, CLI, HTTP API and MCP read the same saved "
            "template; a Full Auto request may override it."
        ),
        options=(
            level(
                "A preset template",
                "Each of the nine ready-made patterns fills the field and makes it read-only: "
                "`{album_artist}/{album}/{disc_track} - {title}.mp3` (the default), `{title} - "
                "{artist}.mp3`, `{artist} - {title}.mp3`, `{artist}/{album}/{disc_track} - "
                "{title}.mp3`, `{album_artist}/{album}/{title}.mp3`, `{disc_track} - {artist} - "
                "{title}.mp3`, and three with the year: "
                "`{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3`, "
                "`{album_artist}/<{year} - >{album}/{disc_track} - {title}.mp3` and "
                "`{first_letter}/{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3`.",
            ),
            level(
                "A custom template",
                "Custom template makes the field editable and keeps your text while you "
                "compare patterns. It takes these parts: `{album_artist}`, `{album}`, `{year}`, "
                "`{artist}`, `{title}`, `{disc_track}`, `{track}`, `{disc}`, `{genre}`, "
                "`{first_letter}`, `{edition}` and `{release_type}`. The buttons under Parts of "
                "a pattern add them. The pattern "
                'starts in the Library folder, has no empty, "." or ".." folder, and ends in '
                "`.mp3`, which stands for each file's own extension. Desktop, terminal, HTTP API "
                "and MCP refuse to save a pattern that does not work and say what is wrong.",
            ),
            level(
                "Text between < and >",
                "It is left out when a part in it has no value. `{album}< ({year})>` gives "
                "`Coastlines (1987)`, and `Coastlines` without a year. `{year}`, `{genre}`, "
                "`{edition}`, `{release_type}`, `{track}` and `{disc}` can be missing, so they "
                "must stand between the two signs. "
                "`{track}` and `{disc}` belong in the file name: in a folder they would split an "
                "album.",
            ),
            level(
                "Edition and release type in folders",
                "The release you approved in Review may differ from your disc. "
                "`{album}< ({edition})>< [{release_type}]>` can give `North Pier (2012 remaster) "
                "[Live]`. Each part needs agreement from three quarters of the known values. "
                "An approved release without a comment counts as no edition. Comments over 40 "
                "characters are omitted. The type is in English. To keep two versions in "
                "separate folders, give them different album titles.",
            ),
            level(
                "The year, the genre and the first letter",
                "All songs of an album get the same one in a folder, so they share it. The year "
                "is the one research found for the album, or the one at least three quarters of "
                "its dated songs carry; the preview says so when they differ. Otherwise the album "
                "gets no year. BeatNeat uses the genre found by research. If research found none, "
                "the songs with a genre must agree. The first letter "
                'is the album artist\'s, without "The"; numbers and signs give 0-9. A folder has '
                "one only when all songs of the album give the same; in a file name each song has "
                "its own. A part that does not fit beside a long album name, or that would give "
                "the album the folder of another one, is left out of the folder too.",
            ),
            level(
                "An album that has a folder already",
                "When the template gives that folder, with a year or without one, the album keeps "
                "it, also when its year changes later, and new songs join it. To give the album "
                "its year, select all its songs in the Library, right-click and choose Rename. "
                "Rename moves up to 256 songs at once, so a larger album keeps its folder. Disc "
                "folders such as CD1 stay. The same rules apply to the edition and release type. "
                "The default pattern still names each song by itself.",
            ),
            level(
                "Another template later",
                "Choosing one moves nothing by itself. The next Apply files its song by the new "
                "template, even when the rest of the album is still in a folder of the old one. "
                "One Rename of the whole album brings all its songs over in one go.",
            ),
            level(
                "A flat template (file name only)",
                "A template without a folder separator, such as `{artist} - {title}.mp3`, renames "
                "each file inside its current folder and never moves it; in a deep folder the name "
                "is shortened so the path fits.",
            ),
            level(
                "A folder template",
                "A template with folders, such as the default, reorganizes each file below its "
                "library root into the rendered folders, creating them as needed. The "
                "Example below the field says Keep current folder or Reorganize from library root "
                "before you save.",
            ),
        ),
        default=(
            "`{album_artist}/{album}/{disc_track} - {title}.mp3`: one folder per album artist and "
            "album, with the disc and track number keeping the album's order inside it."
        ),
        interactions=(
            "Used only while Advanced mode is `standardized`; it stays saved under Keep "
            "current path. `{disc_track}` follows Single-disc numbering; the file name is "
            "bounded by Longest file name and Longest file name (bytes), the whole path by "
            "Full path limit. The template is bound into the Full Auto preview, so changing "
            "it invalidates a pending confirmation ID."
        ),
        when_to_change=(
            "Pick the preset that matches how you browse: a flat preset such as `Artist - "
            "Title` keeps your folder layout, a folder preset files tracks by album. Use "
            "Custom template only for a combination the ready-made patterns lack, and check the "
            "Example before saving."
        ),
        safety=(
            "The template shapes names only, never tag values. Each value is cleaned for Windows "
            'in the path only: characters Windows forbids become "_", a reserved name such as '
            'CON gets a leading "_", a leading "." is written as a one-dot leader, a missing '
            "value renders as Unknown Artist, Unknown Album, Untitled or Unknown Track outside < "
            "and >, and a value too long for the path is shortened at a word break while the tag "
            "keeps it whole. Changing the pattern moves no file by "
            "itself. Every rename still needs the exact preview, a verified backup and Undo."
        ),
        example=(
            "With the default pattern, track 3 on disc 1 of Coastlines by Alder renders as "
            "Alder/Coastlines/01-03 - Low Tide.mp3."
        ),
    ),
    "include_disc_when_single": SettingDetails(
        decides=(
            "On keeps the disc prefix when the disc total is 1 or unknown, so every album's names "
            "share one shape; either way a track without a disc number shows only its track "
            "number. It matters only for templates that use `{disc_track}` (the default preset, "
            "`Artist/Album/Disc-Track - Title` and `Disc-Track - Artist - Title`) while Advanced "
            "mode is standardized: in Review Apply, Full Auto, the standalone Rename and the "
            "artist-name unification, and in the duplicate-copies audit's standard name. The "
            "desktop, CLI, HTTP API and MCP read the same saved setting."
        ),
        options=(
            on(
                "A track with a disc number renders disc and track (`01-03`), also when its disc "
                "total is 1 or unknown, so every album's names share one shape.",
            ),
            off(
                "A track whose disc total is 1 or unknown renders the track number alone (`03`); a "
                "release with two or more discs keeps the disc prefix (`02-05`).",
            ),
        ),
        default=(
            "On (`01-03`): file names have one shape whether an album has one disc or several."
        ),
        interactions=(
            "Read only with a Path template that uses `{disc_track}` and with Advanced mode "
            "standardized; it is saved even while Keep current path is selected, and the "
            "Example shows its effect. It is bound into the Full Auto preview, so "
            "changing it invalidates a pending confirmation ID. Either way, a track without a "
            "disc number renders the track number alone and one without a track number "
            "renders `Unknown Track`."
        ),
        when_to_change=(
            "Turn it off if you prefer `03 - Title.mp3` for ordinary albums; leave it on for "
            "uniform names across single- and multi-disc albums."
        ),
        safety=(
            "It changes names only: disc and track tags are never changed by it, and a rename it "
            "causes still goes through the exact preview, a verified backup and Undo."
        ),
        example=(
            "For track 3 on a one-disc album, the same template uses 01-03 with this on and 03 "
            "with it off."
        ),
    ),
    "filename_max_characters": SettingDetails(
        decides=(
            "A new value renames nothing until the next standardized write or Rename shows each "
            "new name in its preview, and the stricter of this and Longest file name (bytes) "
            "decides. When a rendered name would be longer, the text fields the template uses "
            "(`{title}`, `{artist}`, `{album_artist}`, `{album}`) are shortened to one shared "
            "length, at a word break when possible, until it fits; `{disc_track}` and the "
            "template's own text are kept. It is read wherever a standardized name is rendered "
            "(Review Apply, Full Auto, the standalone Rename, the artist-name unification), in "
            "every interface."
        ),
        options=(
            level(
                "32-179 characters",
                "Shorter names than the default: more long titles and artists are shortened in "
                "file names, at a word break where possible; at 32 most titles and artists are cut "
                "to a few words.",
            ),
            level(
                "180-255 characters",
                "The default and longer names: more of a long title stays whole. A name must also "
                "fit Longest file name (bytes) and the file system's limit of 255 per name, so "
                "toward 255 the byte limit decides first for names with non-ASCII characters.",
            ),
        ),
        default=(
            "180 characters: room for long titles and artists. The copies a write creates beside "
            "the file bound their own names, so this limit needs no room for them."
        ),
        interactions=(
            "Applies together with Longest file name (bytes); the stricter one decides. Full "
            "path limit and the 240-character limit of the path below the library root can "
            "shorten a name further. Used only while Advanced mode is standardized. It is not "
            "bound into the Full Auto preview: a run renders with the value saved when it "
            "writes."
        ),
        when_to_change=(
            "Lower it when another program, player or backup target struggles with long names; "
            "raise it toward 255 to keep long titles, such as classical works or medleys, whole."
        ),
        safety=(
            "Only names the template renders are bounded: a name kept by Keep current path, a "
            "locked filename or a Keep current filename decision is never shortened (a kept "
            "path that is too long to keep follows Paths too long to write, Paths too long to "
            "write), and tags are never cut. Changing it renames nothing by itself; the next "
            "write or Rename shows each new name in its preview."
        ),
        example=(
            "At 32 characters, a long title in the generated file name may be shortened. The "
            "title tag keeps its full text."
        ),
    ),
    "filename_max_utf8_bytes": SettingDetails(
        decides=(
            "The same limit counted in UTF-8 bytes, the unit Linux file systems count (a QNAP or "
            "Synology NAS behind an SMB share allows 255 bytes per name). An ASCII character takes "
            "one byte, an accented letter two, a typographic apostrophe or a fraction slash three. "
            "A rendered name over this limit is shortened like an over-long one; it is read by the "
            "same operations, in every interface."
        ),
        options=(
            level(
                "64-254 bytes",
                "Leaves headroom for a system with a smaller per-name limit, at the cost of "
                "shorter names with non-ASCII text (64 bytes hold about 21 three-byte characters); "
                "for ASCII-only names it acts as a second character limit.",
            ),
            level(
                "255 bytes",
                "The most a NAS name may hold: every rendered name fits a NAS, and only names with "
                "non-ASCII characters can reach it before Longest file name does.",
            ),
        ),
        default=(
            "255 bytes, the most a NAS name may hold. Rendered names are bounded in bytes as well "
            "as in characters, and the staged copy a write creates beside a file bounds its own "
            "name: otherwise a valid 176-character, 190-byte name could get a 262-byte staged "
            "copy beside it and fail its batch."
        ),
        interactions=(
            "Applies together with Longest file name; the stricter one decides. Write "
            "readiness checks every name a write creates against 255 UTF-8 bytes and 255 "
            "UTF-16 units whatever this value (see Full path limit, Full path limit). Used "
            "only while Advanced mode is standardized; not bound into the Full Auto preview."
        ),
        when_to_change=(
            "Keep 255 for a NAS or Windows library. Lower it only when the files are copied to a "
            "system with a smaller per-name byte limit."
        ),
        safety=(
            "Tags keep every byte, a kept current name is never shortened by this limit, and a "
            "name a write "
            "creates is still checked by write readiness before the batch starts."
        ),
        example=(
            "The accented letter é takes two UTF-8 bytes. It uses two places in the byte limit "
            "and one in the character limit."
        ),
    ),
    "path_length_limit": SettingDetails(
        decides=(
            "Automatic checks 259 characters per path, 247 for a new folder, only where this "
            "process cannot use long paths, so a computer with long-path support is not "
            "restricted. The renderer shortens a standardized path to fit beside its library "
            "root; write readiness refuses a file before a batch starts (`not_writable_path`, "
            "cause `path_too_long`) when a path its write would create is too long: the new name "
            "and folders, the staged copy, the recovery folder and backup, and the rollback and "
            "Undo copies. Review Apply, Full Auto, the artist-name unification, the "
            "release-identity, credits and comment-frame repairs and the carry of reviewed values "
            "onto a kept duplicate copy read it in every interface, and the executors check again "
            "before recording an intent."
        ),
        options=(
            choice(
                "auto",
                "Automatic: this computer's long-path support",
                "Checks 259 characters per full path (247 for a folder a write creates) only when "
                "this BeatNeat process cannot use long paths (the Windows long-path policy is "
                "off, or Windows is older than 10 version 1607); with long-path support, or off "
                "Windows, no full-path limit applies.",
            ),
            choice(
                "windows_max_path",
                "Windows 260-character paths (MAX_PATH)",
                "Always checks 259 characters per full path and 247 per new folder, and renders "
                "paths to fit, so every file stays usable by Windows programs without long-path "
                "support even when this computer has it.",
            ),
            choice(
                "long_paths",
                "Long paths (no full-path limit)",
                "No full-path check and no full-path shortening; names keep their name limits and "
                "the path below the library root its 240 characters. If the computer cannot open "
                "such a path after all, the write fails at the file system and the batch is "
                "restored from its backups.",
            ),
        ),
        default=(
            "Automatic: the check matches what this computer can create, so a Windows without "
            "long-path support never starts a write it cannot finish, and a computer with it is "
            "not restricted needlessly."
        ),
        interactions=(
            "It bounds the paths that Path template, Longest file name and Longest file name "
            "(bytes) produce, and the backup paths below Backup directory, where a deep "
            "backup root leaves less room. It is not bound into the Full Auto preview: write "
            "readiness reads the saved value when it checks."
        ),
        when_to_change=(
            "Choose Windows 260-character paths when other Windows programs or computers without "
            "long-path support use the same library. Long paths is rarely needed, because "
            "Automatic already applies no limit where long paths work."
        ),
        safety=(
            "A path that does not fit never leaves a batch half written: the file is left out "
            "before anything is written, reported with each path's role, length and maximum, and "
            "the rest of the batch goes ahead. Tags are never shortened to make a path fit."
        ),
        example=(
            "Choose Windows 260-character paths if an older player needs them. A 265-character "
            "destination must be shortened or held before writing."
        ),
    ),
    "over_long_paths": SettingDetails(
        decides=(
            "What a write does with a file whose current path is too long to keep: more than "
            "240 characters below the library root (counted as Windows counts them, so a "
            "character outside the Basic Multilingual Plane, such as an emoji, counts two), "
            "or less where Full path limit leaves less room beside the library root. Every "
            "write that would otherwise keep the path reads it: the genre repair's genre-only "
            "writes, Review approvals and Full Auto under Keep current path or with a kept "
            "file name, and the credits, release-ID, comment-frame, Plex artist-ID and "
            "artist-name tools, in every interface. Library health lists such files as 'N "
            "files have paths too long to write' with Shorten names, under either value."
        ),
        options=(
            choice(
                "shorten",
                "Shorten the name to fit",
                "The file is renamed as part of the same write: its standard name from the "
                "naming settings (Path template, Path template, rendered from the values the "
                "write writes; in the current folder for a file-name template), shortened at "
                "a word break until the path fits. Its folders change only when the name "
                "alone cannot fit. A name another file holds gets the first free number, such "
                "as 'Name (2).mp3'. The preview says 'Renamed to fit: old name -> new name' "
                "for each such file and counts them.",
            ),
            choice(
                "skip",
                "Leave it and skip the file",
                "The file is left exactly as it is and is not written. The preview says "
                "'Skipped: the path is too long (setting)', the result lists it with that "
                "reason, and the rest of the run goes on.",
            ),
        ),
        default=(
            "Shorten the name to fit: a file whose path is too long can "
            "otherwise never be written, so every later repair, approval or tool would skip it "
            "again."
        ),
        example=(
            "Albums\\Various Artists\\The Grand Novelty Songbook; Fifty Years of the Silliest "
            "Records Ever Pressed on Shellac or Vinyl, Disc 1\\05 Pip Mallory & His Washboard "
            "Band & Pip Mallory - Does Your Lemonade Lose Its Fizz (on the Porch Swing "
            "Overnight).mp3 is 247 characters. Under Shorten the name to fit, its genre write "
            "renames it in the same folder to 'Pip Mallory & His Washboard Band - Does Your "
            "Lemonade Lose Its Fizz (On The Porch Swing Overnight).mp3' (230 characters with its "
            "folders); under Leave it and skip the file the genre repair leaves it out and writes "
            "the rest."
        ),
        interactions=(
            "The new name follows Path template, Single-disc numbering, Longest file name and "
            "Longest file name (bytes), also under Keep current path (Advanced mode), where "
            "the saved template is used for this rename only. The stricter of 240 characters "
            "and Full path limit decides what is too long. One exception: the duplicates "
            "removal and the duplicates user-data restore never rename the copy they keep, "
            "because the removed copies' playlist entries and Plex user data are bound to "
            "that copy's path; such a group is left out with the advice to shorten the name "
            "first (Library health: Shorten names), then run again."
        ),
        when_to_change=(
            "Keep Shorten the name to fit. Choose Leave it and skip the file only when another "
            "program depends on these exact file names and you will rename them yourself."
        ),
        safety=(
            "A rename to fit is the same journaled transaction as the write, with its "
            "verified backup and Undo, the Plex playlist carry and the Plex synchronization "
            "of the new path; the file's own rating and play-count tags stay in the file. "
            "Plex indexes the renamed file as a new item: its Plex stars, plays, collections "
            "and labels are given to the new item once Plex indexes it (Ratings and plays, "
            "Ratings and plays); the preview says so. Tags are never shortened, and a kept "
            "name that is safe is never refused only because the renderer would spell it "
            "differently (for example '09 F__k That.mp3')."
        ),
    ),
    "original_album_policy": SettingDetails(
        decides=(
            "When an early soundtrack edition and a later studio album both qualify, the default "
            "proposes the studio album, and after a change the next pass researches ambiguous or "
            "unresolved tracks again. It shapes the proposals Review shows and the ones Full Auto "
            "works from (Process To Approval, Process To Approval, Identifying tracks, Deep "
            "Research); the policy itself writes nothing. Every interface reads the same saved "
            "setting."
        ),
        options=(
            choice(
                "earliest_album",
                "Original artist album · Recommended",
                "Releases rank by type first: an official, non-compilation album credited to the "
                "performer, then an untyped release, each ordered by its release group's first "
                "date (the album's original date, not a reissue's). Compilations and other "
                "secondary contexts never lead the album list.",
            ),
            choice(
                "earliest_release",
                "Earliest dated album edition",
                "The releases that qualify as an album context rank by their own edition date "
                "first, then by official status, ahead of their type: the earliest dated edition "
                "leads even when another release is the performer's studio album. In the lists "
                "identification and Deep Research rank, singles and EPs are still not album "
                "contexts; Deep Research proposes the original single only when no album "
                "qualifies, as under the default.",
            ),
            choice(
                "prefer_user_edition",
                "Legacy: prefer the existing edition (not offered)",
                "A value older versions stored, no longer offered. Identification, Deep Research "
                "and the research stamps treat it as `earliest_album`; Settings shows Original "
                "artist album, and saving Settings stores `earliest_album`.",
            ),
        ),
        default=(
            "Original artist album: a song is proposed on the album its performer first released "
            "it on, with that album's original date; the original release policy and its guards "
            "are built around this choice."
        ),
        interactions=(
            "Recorded with Featured-artist credit and Featured-artist format in the research "
            "policy stamp (`deep-v12-<album>-<credit>-<join>`): after a change, an ambiguous "
            "or unresolved result is no longer settled and the next processing pass "
            "researches the track again, and Full Auto holds a byte-identical copy whose "
            "written twin was researched under the other value "
            "(`written_twin_policy_changed`). The value is bound into the Full Auto preview, "
            "so changing it invalidates a pending confirmation ID."
        ),
        when_to_change=(
            "Keep the default for an album-oriented library. Choose Earliest dated album edition "
            "only to rank a song's first dated edition first (a typed single still never leads); "
            "expect unsettled research to run again, and review the new proposals."
        ),
        safety=(
            "The policy only orders research: a proposal is written after an approval or a proven "
            "Full Auto route, through the preview, a verified backup and Undo. The original "
            "release policy's guards (live sources, bonus tracks, much later LPs, hits "
            "collections) mark and hold proposals under either value."
        ),
        example=(
            "An early soundtrack edition and a later studio album both qualify. The default "
            "ranks the artist's studio album first. Earliest dated album edition ranks the "
            "soundtrack first."
        ),
    ),
    "featured_artist_policy": SettingDetails(
        decides=(
            "With Include and standardize, the guest stays, joined by Featured-artist format "
            "whatever spelling the provider used, and Full Auto no longer writes on its own a "
            "proposal that drops a guest. By default the Artist tag names the primary act alone, "
            'and a proposal that drops a "feat." credit is accepted. A provider credit such as '
            '"Primary feat. Guest" (also "featuring", "ft.", with or without the dot, in '
            "any case, also with a look-alike dot) is projected through this setting when "
            "identification and Deep Research build proposals and again each time the Review "
            "queue is read, so a change shows in Review at once; approvals in every interface "
            "freeze the value shown. It also steers Full Auto's artist gate and the track artist "
            "the artist-name unification writes for a featured credit. It changes the Artist "
            "only, never the album choice. Every interface reads the same saved setting."
        ),
        options=(
            choice(
                "primary_only",
                "Primary artist only (remove featured artist) · Recommended",
                'The proposed Artist is the primary act alone ("Primary feat. Guest" → '
                '"Primary"); the full credit stays in the evidence. Full Auto treats dropping the '
                "guest from the file's current credit (its tag or its file name) as this "
                "setting's decision, not as a re-credit, so a strong row writes the primary act "
                "automatically; the primary act must still be the proposed one. The unification "
                "writes the primary act as a featured credit's track artist.",
            ),
            choice(
                "include_featured",
                "Include and standardize featured artist",
                "The proposed Artist keeps the guest, joined with Featured-artist format whatever "
                'spelling the provider used ("Primary ft. Guest" → "Primary feat. Guest"). '
                "Full Auto's artist gate does not treat a dropped guest as the same act: a "
                "proposal without a guest the file's credit names is a re-credit, which Full Auto "
                "does not write on its own. The unification writes the primary act, the join and "
                "the guest as the track artist.",
            ),
        ),
        default=(
            "Primary artist only: the Artist tag names one act, as the album artist does, and the "
            "complete provider credit stays in the evidence."
        ),
        example=(
            'Shaggy "It Wasn\'t Me" (2000), credited "Shaggy feat. Rikrok" (a file may spell it '
            '"Shaggy Feat Rikrok"): with "Primary artist only" the proposed Artist is "Shaggy"; '
            'with "Include and standardize featured artist" it is "Shaggy feat. Rikrok" ("Shaggy '
            'featuring Rikrok" or "Shaggy ft. Rikrok" under the other formats). The album artist '
            'is "Shaggy" either way under the default Featured artist as album artist.'
        ),
        interactions=(
            "Featured-artist format is used only with Include, and Settings disables it "
            "otherwise. The album artist is decided apart: Featured artist as album artist "
            'writes the primary act by default whatever this value. A "with" guest ("Toby '
            'Keith with Willie Nelson") and a joint credit ("Hall & Oates", a duet such as '
            '"Peabo Bryson & Regina Belle") are not featured credits: proposals keep them as '
            "credited under either value, and a duet's album follows the duet rule (Duet) and "
            "the duet-without-primary-album rule (Duet without the primary artist's album). "
            "Both featured settings are recorded in the research policy stamp with "
            "Original-album policy: after a change, an ambiguous or unresolved result is "
            "researched again on the next processing pass, and Full Auto holds a copy whose "
            "written twin was researched under the other value "
            "(`written_twin_policy_changed`). Both are bound into the Full Auto preview, so a "
            "change invalidates a pending confirmation ID. The artist-name unification always "
            "writes the primary act as the album artist."
        ),
        when_to_change=(
            "Choose Include when you want guests in the Artist tag and in names rendered from "
            "`{artist}`; keep the default for one act per Artist tag."
        ),
        safety=(
            "The provider's complete credit stays in evidence either way; a Keep current Artist "
            "field keeps the file's artist, and values a reviewer typed or a written twin's values "
            "are shown exactly, never re-projected. Nothing is written until an approval or Full "
            "Auto writes through the preview, a verified backup and Undo."
        ),
    ),
    "featured_artist_join_style": SettingDetails(
        decides=(
            "The word written between the primary act and a featured guest while "
            "Featured-artist credit is Include and standardize; under its default, Primary "
            "artist only, no guest is written and this word is unused. Every provider "
            'spelling ("feat.", "feat", "featuring", "ft.", "ft", in any case, also with a '
            "look-alike dot) becomes this one spelling in the proposed Artist, in Review, in "
            "approvals and in the track artist the artist-name unification writes. Every "
            "interface reads the same saved setting."
        ),
        options=(
            choice(
                "feat.",
                "feat. · Recommended",
                'Credits read "Primary feat. Guest", whatever spelling the provider or the file '
                "used.",
            ),
            choice(
                "featuring",
                "featuring",
                'Credits read "Primary featuring Guest".',
            ),
            choice(
                "ft.",
                "ft.",
                'Credits read "Primary ft. Guest".',
            ),
        ),
        default=(
            'feat. ("Primary feat. Guest"), the short conventional form the desktop marks as '
            "recommended."
        ),
        example=(
            'Shaggy "It Wasn\'t Me" (2000), credited "Shaggy Feat Rikrok" in a file and "Shaggy '
            'feat. Rikrok" by a provider, under Include and standardize: with "feat." the Artist '
            'is "Shaggy feat. Rikrok", with "featuring" "Shaggy featuring Rikrok", with "ft." '
            '"Shaggy ft. Rikrok". Under Primary artist only it is "Shaggy" whatever this value.'
        ),
        interactions=(
            "Read only while Featured-artist credit is `include_featured`; Settings disables "
            'the list otherwise. It never joins a "with" guest or a joint credit ("Hall & '
            'Oates"), which stay as credited, and the album artist follows Featured artist as '
            "album artist. It is part of the research policy stamp and of the Full Auto "
            "preview whatever the credit setting, so even under Primary artist only a change "
            "makes unsettled research run again, holds written-twin copies "
            "(`written_twin_policy_changed`) and invalidates a pending Full Auto confirmation "
            "ID."
        ),
        when_to_change=(
            "Change it only to match a convention your library already uses; under Primary artist "
            "only it has no visible effect."
        ),
        safety=(
            "It changes only the joining word: the primary act, the guest's name and the full "
            "provider credit in evidence stay as they are, and every write still needs the "
            "preview, a verified backup and Undo."
        ),
    ),
    "artist_name_canonical_source": SettingDetails(
        decides=(
            "Which source names an artist's one exact spelling when neither your override nor "
            "a confirmed unification has recorded one: the title of Plex's agent-matched "
            "artist (with look-alike stand-ins written as the real characters) or "
            "MusicBrainz's name, and after both the spelling most files use. Library > Artist "
            "Names reads it (artist names check, unification preview), and so do the Plex "
            "artist audit, repair and merge (Plex artists check, repair preview, merge "
            "preview), which take each artist's spelling from the same authority. Every "
            "interface reads the same saved setting."
        ),
        options=(
            choice(
                "plex",
                "Plex's matched artist, then MusicBrainz · Recommended",
                "The title of the artist's one Plex agent-matched item wins, even over a "
                'MusicBrainz name that differs only in styling ("Blink-182" over "blink-182"); '
                "MusicBrainz's name is used where Plex has no single match, then the most files' "
                "spelling.",
            ),
            choice(
                "musicbrainz",
                "MusicBrainz, then Plex's matched artist",
                "MusicBrainz's name wins when it is a spelling of the same artist, then Plex's "
                "matched title, then the most files' spelling.",
            ),
        ),
        default=(
            "Plex's matched artist first: the album-artist spelling Plex already "
            "shows for the act is kept, so the artist you browse in Plex is not renamed; "
            "MusicBrainz fills in where Plex has no match."
        ),
        interactions=(
            "Your override (artist names overrides set) and a spelling a confirmed "
            "unification recorded come first whatever this value, so a change re-spells only "
            "artists without one. Plex is read only with Plex integration; without it, or "
            "when Plex has no agent match for an act, both values give the same spelling. The "
            "Plex artist merge uses this spelling; Merge spelling and Merge spelling, several "
            "matches decide only where there is none. Featured-artist credit decides how a "
            "featured credit is unified. Approvals and Full Auto converge only to recorded "
            "spellings, so the value reaches them through a unification; it is in neither the "
            "Full Auto preview nor the research stamp."
        ),
        when_to_change=(
            "Choose MusicBrainz first when you prefer MusicBrainz's styling of names (case and "
            "punctuation) to the titles Plex's agent shows; run the Artist Names audit afterwards "
            "to see which artists change."
        ),
        safety=(
            "Changing it writes nothing: a spelling reaches files only through a confirmed "
            "unification (artist and album-artist tags only, with a verified backup and Undo) or a "
            "confirmed Plex repair or merge. A look-alike stand-in is never canonical, distinct "
            "MusicBrainz artists or Plex agent matches are never merged, and an artist whose "
            "sources conflict waits for your decision."
        ),
        example=(
            "For a confirmed match where Plex spells an act Alder Lane and MusicBrainz spells "
            "it ALDER LANE, Plex first chooses Alder Lane."
        ),
    ),
}
