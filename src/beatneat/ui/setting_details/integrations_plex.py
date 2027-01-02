"""Explanations of Settings > Integrations: the Plex connection, its syncs, retries and scans."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "plex_enabled": SettingDetails(
        decides=(
            "Whether BeatNeat works with a Plex Media Server at all. While it is on, Sync "
            "Plex and Sync Plex Folder in the desktop, Plex sync, `plex.folder_sync`, the "
            "Plex comparison, the Plex audits and repairs (`plex.artists.*`, "
            "`plex.album_duplicates.*`, the misfiled-tracks list), playlist carry, Plex links "
            "(Plex track links), the automatic sync after Apply and Full Auto's Plex stage "
            "can run, provided the connection settings below are complete. The desktop, CLI, "
            "HTTP API and MCP read the same saved value; the settings update saves it."
        ),
        options=(
            on(
                "Plex operations may run once the server URL, a stored token, a music library and "
                "both mapping roots are set, and every comparison first checks the server and "
                "token live. The artist-name audit also reads Plex's artists, the duplicate-copies "
                "removal reads the static playlists, and the Windows music root (when the folder "
                "exists) counts as a library root for writes and renames beside the saved scan "
                "roots."
            ),
            off(
                "Nothing is compared, synchronized or changed in Plex: Plex operations refuse "
                "with a request to enable Plex integration, Apply and Full Auto skip their "
                "Plex stage whatever the Update mode, the artist-name audit works without "
                "Plex's artists and the Plex artwork source is not used. Only an explicit "
                "Test & Discover, Plex status or the Plex libraries list contacts the server."
            ),
        ),
        default=(
            "Off: Plex is optional, and BeatNeat sends nothing to a Plex server until you "
            "enable it and complete the connection (server, token, library, path mapping)."
        ),
        interactions=(
            "Plex connection and sync settings take effect while this is on. Plex music "
            "sidecars use their own switch. Full Auto's Plex stage and the sync after Apply "
            "also need Update mode Automatic; Plex source and the Plex spelling of Artist "
            "name spelling need it too. The desktop's Sync Plex additionally waits for a "
            "passed Test & Discover of the saved Server URL, Plex token, Music library and "
            "both roots. It is machine-local: settings profiles do not carry it, and an "
            "import keeps this computer's value."
        ),
        when_to_change=(
            "Turn it on once your Plex server shows this music library and Plex should show the "
            "tags BeatNeat writes. Turning it off stops all Plex traffic without forgetting "
            "the connection settings."
        ),
        safety=(
            "Neither value changes a media file: Plex is only updated from the files through its "
            "own API (fields, posters, scans, merges, playlist entries), never the files from "
            "Plex, and a Plex failure never rolls back a committed file write."
        ),
        example=(
            "Turn this on after choosing a server, music library and path mapping so Compare "
            "can check the matching Plex tracks."
        ),
    ),
    "plex_music_nfo_enabled": SettingDetails(
        decides="Whether to offer local artist and album sidecar previews for scanned folders.",
        options=(
            on("Preview the exact XML and choose whether to write it beside the music."),
            off("Explain why sidecar export is unavailable. Undo remains available."),
        ),
        default="Off. Choose On when preparing a library for Plex's music NFO agent.",
        interactions=(
            "Choose a recovery folder first. Preview and write work locally. "
            "Checking what Plex shows after a refresh needs the configured Plex connection."
        ),
        when_to_change=(
            "Enable it when you want to review sidecars for a Plex Media Server 1.43.5 or newer."
        ),
        safety=(
            "A current preview fixes the target and the new bytes. Review any replacement "
            "explicitly. The write keeps verified recovery bytes and records an Undo receipt."
        ),
        example=(
            "Select a track in Sea and Sky, choose Album and review its album.nfo before writing."
        ),
    ),
    "plex_server_url": SettingDetails(
        decides=(
            "The address of the Plex Media Server every Plex request goes to: Test & Discover, "
            "comparisons and syncs, audits and repairs, playlist carry, Plex links and the Plex "
            "artwork source. The desktop, CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level(
                "An HTTP address on a private network",
                "Accepted for localhost, a private or loopback IP address, or a host name that "
                "resolves only to private addresses, like the default. A trailing slash is "
                "removed.",
            ),
            level(
                "An HTTPS address",
                "Accepted for any host, including a server reached over the internet.",
            ),
            level(
                "Anything else",
                "An empty value, another scheme or more than 512 characters is refused when "
                "saved; a path, "
                "query, fragment or user name in the address, or plain HTTP to a public host, "
                "is refused when BeatNeat connects, so every Plex operation fails until it "
                "is corrected.",
            ),
        ),
        default=(
            "`http://localhost:32400`: this computer on Plex's standard port 32400, with plain "
            "HTTP accepted because the host is local. It is right when Plex Media Server runs on "
            "this computer; a Plex server on another machine of the home network (a NAS, for "
            "example) needs its own address, so replace it before you enable Plex."
        ),
        interactions=(
            "With Plex token, Music library, Windows music root and Plex server root it forms "
            "the tested configuration: changing it forgets the passed Test & Discover, so the "
            "desktop's Sync Plex waits for a new test, and a change through changing Settings "
            "also clears the cached Plex path identities and poster fingerprints. "
            "Machine-local: settings profiles do not carry it."
        ),
        when_to_change=(
            "Change it when the Plex server moves to another address or port, or to switch to "
            "HTTPS; then run Test & Discover and save."
        ),
        safety=(
            "The token is never part of the address; it travels only as a request header. "
            "BeatNeat sends no unencrypted request to a public host, and a wrong address only "
            "makes Plex operations fail closed."
        ),
        example=(
            "For a server on a separate host, enter its reachable address, such as "
            "https://plex.example.test:32400."
        ),
    ),
    "plex_credential_ref": SettingDetails(
        decides=(
            "Change… asks for the token with hidden input and stores it in Windows credential "
            "storage, so the settings hold only the name of that entry, never the token. Each Plex "
            "operation resolves it and sends the token as a request header; comparisons, syncs, "
            "audits and repairs refuse to run without a stored token. The desktop, CLI, HTTP API "
            "and MCP read the same saved reference. Choose Test beside the stored token to check "
            "it. Like Test & Discover, it runs whenever Safe Mode is off."
        ),
        options=(
            level(
                "Empty",
                "No token: Test & Discover can still reach the server but reports that a token "
                "is required and proves nothing, and every comparison, synchronization and Plex "
                "repair refuses until a token is stored.",
            ),
            level(
                "A keyring reference",
                "`keyring:` followed by a service and name. Change… asks for the "
                "token (hidden input) and saves it under this reference, filling in "
                "`keyring:beatneat/plex` when the field is empty. Any other form is refused "
                "when saved.",
            ),
        ),
        default=(
            "None: no token is stored until you provide one, and settings must never hold the "
            "token itself."
        ),
        interactions=(
            "Part of the tested configuration with Server URL, Music library and both mapping "
            "roots: changing the reference, or storing a new token, forgets the passed Test & "
            "Discover. Machine-local: settings profiles neither export nor import it."
        ),
        when_to_change=(
            "Set it once when you connect Plex, and store a new token whenever Plex rejects the "
            "old one; keep the default reference unless another entry should be used."
        ),
        safety=(
            "The token is never written to settings, profiles, logs, command output or "
            "Activity; Settings refuses a `plex_token` value and accepts only a `keyring:` "
            "reference."
        ),
        example=(
            "If the credential store cannot resolve the saved reference, Test & Discover asks "
            "you to set up the Plex credential."
        ),
    ),
    "plex_library_key": SettingDetails(
        decides=(
            "Which Plex music library (section) BeatNeat compares, synchronizes, scans and "
            "repairs: every track lookup, metadata edit, folder scan, scan wait and artist or "
            "album operation uses this section. The desktop fills it with Test & Discover; "
            "other clients list the libraries with the Plex libraries list and save the key "
            "with changing Settings."
        ),
        options=(
            level(
                "Empty",
                "No library is selected: every Plex operation refuses until one is discovered "
                "and selected, and the desktop's Sync Plex stays disabled.",
            ),
            level(
                "A library key",
                "The section key Plex reports (letters, digits, hyphens and underscores, at "
                "most 128 characters). Test & Discover lists each music library with its folder "
                "locations and keeps the saved one selected when the server still has it, else "
                "selects the first.",
            ),
        ),
        default=(
            "None: the key belongs to one Plex server and is known only after Test & Discover "
            "has read the server's music libraries."
        ),
        interactions=(
            "Part of the tested configuration (Server URL, Plex token, both roots): a change "
            "forgets the passed test and, through changing Settings, the cached Plex path "
            "identities and poster fingerprints. A Plex sync preview binds it, so a change "
            "invalidates that confirmation ID. Pick the library whose location is Plex server "
            "root. Machine-local: settings profiles do not carry it."
        ),
        when_to_change=(
            "Change it when the files live in another of the server's music libraries, or after "
            "the library was recreated in Plex and got a new key."
        ),
        safety=(
            "BeatNeat reads, edits and scans only this library's items and never changes "
            "Plex's library-wide preferences."
        ),
        example=(
            "If the server has Music and Spoken Word libraries, select Music to scope "
            "comparisons to those tracks."
        ),
    ),
    "plex_windows_root": SettingDetails(
        decides=(
            "Test & Discover proposes the first reachable folder whose last name matches a Plex "
            "library location, and while Plex integration is on that folder also counts as a "
            "library root for writes and renames. Each file below it is translated to the path "
            "Plex knows by replacing this prefix (letter case ignored) with the server root, and "
            "Plex's paths come back the same way; a file outside it cannot be compared or "
            "synchronized. The desktop, CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level(
                "Empty",
                "No mapping: every Plex operation refuses until both roots are set.",
            ),
            level(
                "An absolute folder",
                "A drive or network path (a relative one fails when BeatNeat connects). "
                "Files below it map to Plex; while Plex integration is on and the folder exists "
                "it also counts as a library root for writes and renames beside the saved scan "
                "roots, and a shared-parent scan never goes up to it.",
            ),
        ),
        default=(
            "None: the mapping depends on how this computer reaches the library. Test & "
            "Discover proposes it: the first reachable folder among this field, Default location "
            "and the saved library roots with the folders above them whose last folder name "
            "equals that of a Plex library location."
        ),
        interactions=(
            "Works only with Plex server root; both belong to the tested configuration, so "
            "changing either forgets the passed Test & Discover (and, through changing "
            "Settings, the cached path identities). A Plex sync preview binds the mapping, so "
            "a change invalidates that confirmation ID. Machine-local: settings profiles do "
            "not carry it."
        ),
        when_to_change=(
            "Change it when the drive letter or share used to reach the library changes; it must "
            "name the same folder Plex scans."
        ),
        safety=(
            "The mapping only translates paths and never moves a file. A file is never bound to "
            "another file's Plex item: an exact spelling wins, and a folded match is refused when "
            "the Plex item's own path is another existing file."
        ),
        example=(
            "If your files live below M:/Music, map that root to the folder Plex sees, such as "
            "/shared/music."
        ),
    ),
    "plex_server_root": SettingDetails(
        decides=(
            "Test & Discover takes the server's own name for the library folder from the selected "
            "library's locations, such as /shared/music while Windows reads the same albums under "
            "M:/Music. Every lookup by path, every folder scan request and every path Plex "
            "reports back is translated through it. The desktop, CLI, HTTP API and MCP read the "
            "same saved value."
        ),
        options=(
            level(
                "Empty",
                "No mapping: every Plex operation refuses until both roots are set.",
            ),
            level(
                "An absolute server path",
                "A path starting with / and without .. segments (otherwise every Plex operation "
                "fails until corrected). On a QNAP NAS the volume form "
                "`/share/CACHEDEVn_DATA/<share>` and the short `/share/<share>` count as the same "
                "folder, so Plex paths in either spelling map back.",
            ),
        ),
        default=(
            "None: it is the server's own folder name, which Test & Discover takes from the "
            "selected library's locations (the one whose last folder name matches the Windows "
            "root's)."
        ),
        interactions=(
            "Works only with Windows music root; both belong to the tested configuration, so "
            "changing either forgets the passed Test & Discover (and, through changing "
            "Settings, the cached path identities). A Plex sync preview binds the mapping. "
            "Machine-local: settings profiles do not carry it."
        ),
        when_to_change=(
            "Change it when Plex's library folder moves on the server (another volume or share), "
            "then confirm it with Test & Discover."
        ),
        safety=(
            "It only translates paths: BeatNeat never writes files on the Plex host, and the "
            "folder scans it requests lie below this root (apart from the one full-library "
            "fallback scan a sync may need)."
        ),
        example=(
            "If Plex reads /shared/music and Windows reads M:/Music, use /shared/music so both "
            "apps can find the same album folders."
        ),
    ),
    "plex_sync_mode": SettingDetails(
        decides=(
            "Choose when to compare changed songs with Plex and whether to ask before sending. "
            "Prepare and show me keeps the list on Home even if you close BeatNeat."
        ),
        options=(
            choice(
                "manual",
                "Manual · Recommended while testing",
                "Nothing is sent to Plex after a write. You select tracks (Sync Plex, the "
                "Plex sync preview) or saved roots (Sync Plex Folder, `plex.folder_sync`), "
                "review the comparison and confirm. Full Auto writes the files and leaves "
                "Plex for a later sync.",
            ),
            choice(
                "prepare",
                "Prepare and show me",
                "BeatNeat compares the songs it changed and waits for you to confirm "
                "in Sync to Plex.",
            ),
            choice(
                "automatic",
                "Automatic after a committed Apply",
                "After each committed write the written paths are compared and synchronized "
                "without a confirmation dialog (renamed files with a scan of their folders). "
                "Full Auto runs its Plex stage: safe Plex repairs before research, background "
                "waves of path-stable tracks while later tracks are written, the renamed-track "
                "lane with one scan per folder, the re-grouping repair, and the delayed metadata "
                "and poster re-checks.",
            ),
        ),
        default=(
            "Manual: every Plex change is seen and confirmed while you test the integration, as "
            "the setting's own label recommends; switch to Automatic once Plex syncs look right."
        ),
        interactions=(
            "Needs Plex integration and a complete connection. The value is bound into the "
            "Full Auto preview, so changing it invalidates a pending Full Auto confirmation "
            "ID; a Plex sync preview binds it too. Automatic syncs follow Reconciliation, "
            "When media is blank and the scan settings, and Check posters twice matters only "
            "in Automatic. Prepare and show me also holds back updates after Artist names "
            "and duplicate removal. Ratings and playlist transfers have their own choices."
        ),
        when_to_change=(
            "Choose Automatic for unattended Full Auto batches, so Plex shows each batch's tags, "
            "posters and album grouping without a separate sync; keep Manual to inspect every "
            "Plex change first."
        ),
        safety=(
            "Plex is updated from the files and never the files from Plex, and an "
            "automatic sync is best effort: a Plex failure is recorded separately and never "
            "rolls back the committed write."
        ),
        example=(
            "Choose Manual when you want to preview each Plex sync yourself after applying "
            "changes to a file."
        ),
    ),
    "plex_refresh_metadata": SettingDetails(
        decides=(
            "When on, the matched Plex track gets the file's changed title, track artist and date, "
            "locked, and any different cover uploaded; when off, Plex's own reading of the tags "
            "decides what it shows. Read by every sync: manual and automatic Plex sync, the folder "
            "sync, Full Auto's Plex lanes and re-grouping repairs, and the syncs of the "
            "artist-name unification and the duplicates removal. The desktop, CLI, HTTP API and "
            "MCP read the same saved value."
        ),
        options=(
            on(
                "Title, track artist and date are written exactly as the file has them and "
                "locked; album artist and album are sent together, which re-files the track in "
                "Plex; a different cover is uploaded to the album. A sync whose files all match "
                "a Plex item needs no scan unless it names scan roots. Verification polls until "
                "Plex shows the values, retries a residual difference once and refreshes each "
                "corrected Plex artist once."
            ),
            off(
                "No field is edited or locked: the sync requests the folder scans and waits "
                "only until Plex has the files, the comparison keeps reporting what still "
                "differs, and the result depends on how Plex reads the tags itself. No cover is "
                "uploaded either: neither the post-edit cover upload nor the verification's "
                "single cover retry runs, not even for a track whose sole difference is its "
                "artwork."
            ),
        ),
        default=(
            "On: a direct, locked edit shows the file's values whatever the library-wide Prefer "
            "local metadata preference is, which BeatNeat never changes, and needs no scan "
            "for files whose path did not change."
        ),
        interactions=(
            "Needs Plex integration and applies in both Update modes (Update mode). When "
            "media is blank decides what a blank file field means for the edit. A Plex sync "
            "preview binds it, so changing it invalidates that confirmation ID; it is not "
            "part of the Full Auto preview."
        ),
        when_to_change=(
            "Leave it on. Turn it off only if Plex should take every value from its own scan; "
            "Full Auto's re-grouping repairs then cannot move a misfiled track back."
        ),
        safety=(
            "Neither value writes a media file or changes Plex's library-wide preferences; "
            "values only flow from the files to Plex, and only fields that differ are sent."
        ),
        example=(
            "With direct refresh on, a confirmed sync can set the changed title field on the "
            "matching Plex track and lock it there."
        ),
    ),
    "plex_empty_field_policy": SettingDetails(
        decides=(
            "What a Plex sync does when a field of the file is blank but the matched Plex "
            "track has a value (title, track artist, album artist, album, date or artwork). "
            "It shapes every comparison (the Plex comparison, the Sync Plex preview table) "
            "and every sync, manual or automatic, including Full Auto's Plex lanes and the "
            "artist-name unification's sync. The desktop, CLI, HTTP API and MCP read the same "
            "saved value; Plex status reports it."
        ),
        options=(
            choice(
                "preserve_plex",
                "Preserve existing Plex value · Recommended",
                "The Plex value counts as the expected value: the field is no difference, "
                "nothing is sent, and the comparison lists it under `preserved_plex_fields`.",
            ),
            choice(
                "review_plex",
                "Flag Plex Value for Review",
                "The Plex value is reported as an import suggestion (`plex_import_suggestions`) "
                "and the field stays listed as a difference, but the sync sends nothing for it: "
                "neither Plex nor the file changes.",
            ),
            choice(
                "clear_plex",
                "Clear Supported Plex Album/Date Fields",
                "A blank album or date clears Plex's album or date (the empty date is locked); "
                "a blank title, track artist, album artist or artwork still keeps the Plex "
                "value, as with Preserve.",
            ),
        ),
        default=(
            "Preserve: a sync never deletes a value Plex has only because the file lacks it, "
            "which avoids destructive clearing."
        ),
        interactions=(
            "Needs Plex integration; Clear changes Plex only with Reconciliation on, since "
            "only direct edits clear fields. A Plex sync preview binds it, so changing it "
            "invalidates that confirmation ID; it is not part of the Full Auto preview."
        ),
        when_to_change=(
            "Choose Flag for Review to see which values only Plex has; choose Clear only when "
            "the files' blank albums and dates are intended and Plex should show them blank."
        ),
        safety=(
            "No choice deletes a Plex title, artist, album artist or artwork, and no choice "
            "copies a Plex value into a file."
        ),
        example=(
            "A file's date is blank and Plex has 1998. With Preserve Plex value, the sync "
            "retains 1998 for the Plex track."
        ),
    ),
    "plex_playlist_refresh_existing": SettingDetails(
        decides=(
            "When on, a hand-curated static audio playlist can become a saved recipe's target, "
            "changed only after confirming its full prior and proposed order; when off, recipes "
            "reach only playlists BeatNeat made. Choose that playlist by its exact Plex "
            "identity."
        ),
        options=(
            on("You can also choose an existing static audio playlist made in Plex."),
            off("Refresh is available for playlists made by BeatNeat."),
        ),
        default="Off. Hand-curated Plex playlists stay outside playlist recipes.",
        example=(
            "Turn this on and choose your Folk Favourites playlist to preview a full "
            "refresh using the saved Folk recipe."
        ),
        when_to_change=(
            "Turn it on for this connection if you want a saved recipe to refresh a "
            "playlist you already made in Plex."
        ),
        interactions=(
            "This computer keeps the setting out of portable profiles. "
            "Automatic playlist carry has its own setting."
        ),
        safety=(
            "Every refresh needs confirmation of the full prior and proposed order. "
            "The previous order is journaled for verified Undo."
        ),
    ),
    "plex_playlist_repeat_write_enabled": SettingDetails(
        decides=(
            "Whether BeatNeat can run the scratch restoration check and remove reviewed "
            "repeat occurrences from a static Plex music playlist."
        ),
        options=(
            on("Offers the confirmed scratch check and, after it succeeds, repeat removal."),
            off("Leaves audit, preview, history and Undo available."),
        ),
        default="Off. Turn it on when you are ready to supervise the first scratch check.",
        when_to_change=(
            "Enable this for a script or an assistant that removes repeats with the "
            "plex.playlists.repeats operations. The Playlists page in Tools doesn't need it."
        ),
        interactions=(
            "Desktop, CLI, HTTP and MCP all read this setting. Which occurrence to keep "
            "chooses the proposed position. A Plex version change requires a fresh check."
        ),
        safety=(
            "Each removal requires a current preview and its single-use confirmation. "
            "The tool records each edit and can restore it from its journal after verification."
        ),
        example=(
            "A song plays at positions 2 and 7. Confirm the removal of position 7 to keep "
            "its earlier placement."
        ),
    ),
    "plex_playlist_repeat_keep": SettingDetails(
        decides=(
            "The repeat preview proposes removing the track's other entries, so a track at items "
            "2 and 7 keeps item 2 under First and item 7 under Last."
        ),
        options=(
            choice("first", "First", "Keep the earliest occurrence of each repeated Plex track."),
            choice("last", "Last", "Keep the latest occurrence of each repeated Plex track."),
        ),
        default="First. The earliest occurrence of each repeated track stays in the playlist.",
        when_to_change=(
            "Choose Last when you prefer the later placement of tracks you added more than once."
        ),
        interactions=(
            "The repeat preview shows the song and original position of the kept occurrence "
            "and each proposed removal. Plex entry IDs are available in the details."
        ),
        safety=(
            "Changing the setting only changes the proposal. Playlist edits require a current "
            "preview and verification of exact restoration on the connected Plex server."
        ),
        example=("A track appears at items 2 and 7. First keeps item 2. Last keeps item 7."),
    ),
    "plex_playlist_carry": SettingDetails(
        decides=(
            "The carry covers moves by Apply, Full Auto, the artist-name unification and filename "
            "renames, lossless conversions and duplicate-copy removals, and completes in the Plex "
            "sync that indexes the file's successor. Plex treats a new path as a new item and its "
            "scan deletes the old item with its entries, so before the move BeatNeat records "
            "each entry with its position and neighbours, and once Plex knows the successor (the "
            "renamed file, the FLAC, the kept copy, the restored path of an Undo) puts it at the "
            "same place. Every interface reads the same saved value; `plex.playlists.carry.*` "
            "lists and retries open carries."
        ),
        options=(
            on(
                "Entries are journaled before the file moves (an in-place write captures "
                "nothing) and carried once the successor is in Plex: nothing when the playlist "
                "already holds the successor or Plex relinked the entry, otherwise the successor "
                "is added after the nearest surviving neighbour and the stale entry removed. A "
                "failed playlist read never blocks the file operation; its result says so."
            ),
            off(
                "Nothing is recorded or carried, and carries recorded earlier wait "
                "(`disabled`); Plex drops a moved file's entries when its scan deletes the "
                "old item. The duplicate-copies removal (the duplicate removal preview) then "
                "refuses a group whose removed copy is in a static playlist "
                "(`playlist_carry_off`)."
            ),
        ),
        default=(
            "On: without it, renames, conversions and duplicate removals drop playlist "
            "entries, because Plex deletes the old item and its entries when its scan finds the "
            "file gone."
        ),
        interactions=(
            "Needs Plex integration and a complete connection. A carry completes during the "
            "Plex sync that indexes the successor, in either Update mode, or through Plex "
            "playlists carry confirmation. It is not part of the Full Auto preview."
        ),
        when_to_change=(
            "Keep it on if you use Plex playlists; turn it off only if you do not and want to "
            "save the playlist reads before each move."
        ),
        safety=(
            "Smart playlists and media files never change, no playlist gets a second copy of a "
            "track, nothing is carried while the moved file still sits at its old path, every "
            "change is re-read and verified, and the journal `plex_playlist_carry_events` is "
            "append-only."
        ),
        example=(
            "If a renamed track is added under a new Plex entry, an existing static playlist "
            "can follow it to that entry."
        ),
    ),
    "plex_rename_user_data_carry": SettingDetails(
        decides=(
            "By default, before Apply, Full Auto, a filename rename or a conversion moves a file, "
            "its Plex user data is recorded, and the sync that indexes the new path adds what the "
            "new item lacks. The same holds for Review's bulk apply, the artist-name unification, "
            "the Undo of filename renames, and the file names the genre, credits, release-ID, "
            "comment and Plex artist-ID tools shorten to fit. Plex treats a new path as a new "
            "item: it keeps a listener's rating and plays only when it matches the renamed file "
            "to the same track (the same plex:// guid), and never keeps the old item's "
            "collections and labels. Every interface reads the same saved value; "
            "`plex.renames.user_data.*` lists, carries and undoes."
        ),
        options=(
            choice(
                "carry",
                "Carry them to the renamed file",
                "Before the file moves, its Plex item's user data is recorded (a file whose item "
                "has no rating, plays or tags records nothing). Once Plex indexes the new path, "
                "during the Plex sync that finds it, the new item receives the rating when it has "
                "none, the plays (one scrobble each) unless Plex already shows them for the same "
                "track, and the user-added collections, labels, moods and genres it lacks; each "
                "change is read back. A failed Plex read never blocks the rename; its result "
                "says so.",
            ),
            choice(
                "off",
                "Leave them to Plex",
                "Nothing is recorded or carried by itself: the rating and plays stay only "
                "when Plex matches the renamed file to the same track, and its collections "
                "and labels are lost. Carries recorded earlier wait; Plex renames user data "
                "carry confirmation still carries them on request.",
            ),
        ),
        default=(
            "Carry them to the renamed file: without it, every rename of a track Plex matched to "
            "a local item, or to another guid, loses its stars and plays, and every renamed "
            "track loses its collections and labels."
        ),
        example=(
            "'23 Still.mp3' has 4 stars, 5 plays and the collection 'Road Trip'. Full Auto "
            "renames it to 'Commodores - Still.mp3'; Plex's scan deletes the old item and "
            "adds a new, empty one. The sync that indexes it gives the new item 4 stars, 5 plays "
            "and 'Road Trip'."
        ),
        interactions=(
            "Needs Plex integration and a complete connection. The carry happens during the "
            "Plex sync that indexes the renamed file, in either Update mode, or through Plex "
            "renames user data carry confirmation when Plex indexed it on its own. "
            "Independent of Playlists. Removals are not renames: the duplicate-copies removal "
            "carries a removed copy's user data itself (Duplicate copies: user data). The "
            "plays and the rating are those of the Plex token's account."
        ),
        when_to_change=(
            "Keep it on if you rate tracks or use play counts, collections or labels in Plex; "
            "turn it off only to save the Plex reads before each rename."
        ),
        safety=(
            "Media files never change, a rating the new item already has is kept, plays are "
            "not added twice for the same track, every change is re-read and journaled in the "
            "append-only `rename_user_data_events`, and Plex renames user data undo takes a "
            "carry back. Plex has no setter for a play count or a last-played time: plays are "
            "scrobbled (at most 1,000 per file) and the last-played time becomes the carry's; "
            "skips are not carried."
        ),
    ),
    "plex_read_retry_attempts": SettingDetails(
        decides=(
            "How many times in all BeatNeat sends a Plex read that Plex did not answer: a "
            "timeout (no answer within 10 s), a refused or reset connection, an incomplete "
            "response, or HTTP 429, 502, 503 or 504. Reads are the JSON requests for tracks, "
            "albums, artists, playlists and status made by every Plex operation (syncs and "
            "comparisons, Full Auto's Plex stage, the artist-name unification, release-id batch "
            "checks, audits and repairs) on every interface. Test & Discover and Plex links send "
            "each read once."
        ),
        options=(
            level(
                "1",
                "Each read is sent once: the first unanswered read fails its operation.",
            ),
            level(
                "2-10",
                "An unanswered read is sent again after 2, 4, 8 and then 15 s, up to this many "
                "sends in all, while the operation's retry window is open; higher values ride "
                "out longer busy spells, lower ones fail sooner.",
            ),
        ),
        default=(
            "4: right after a batch write Plex rescans the changed files and can leave a heavy "
            "read unanswered while it still answers light requests; sent only once, such a read "
            "fails a release-id batch check or an artist-name batch's sync."
        ),
        interactions=(
            "Busy-server retry window bounds it: at 0 nothing is retried whatever this value. "
            "Needs Plex integration. Not part of any preview or confirmation ID."
        ),
        when_to_change=(
            "Raise it when syncs after large batches fail because Plex is unavailable; set 1 to "
            "see failures at once while diagnosing a server."
        ),
        safety=(
            "Only reads are sent again: a refused request (HTTP 401, 404, 500) or an unreadable "
            "answer is not, nothing that changes Plex (an edit, an artwork upload, a merge, a "
            "scan request) is ever sent twice by it, and the read parallelism is unchanged."
        ),
        example=(
            "With four attempts, a transient read failure can use the initial request and up to "
            "three retries inside the retry window."
        ),
    ),
    "plex_read_retry_seconds": SettingDetails(
        decides=(
            "The window opens at a sync's, audit's or batch check's first unanswered read; once "
            "it closes, later unanswered reads fail at once, so a stopped Plex costs this time "
            "once, not per request. Each operation has its own window. The desktop, CLI, HTTP API "
            "and MCP read the same saved value."
        ),
        options=(
            level(
                "0",
                "Never retries: each read is sent once, whatever Busy-server attempts says.",
            ),
            level(
                "1-900 s",
                "Retries of unanswered reads may start until this many seconds after the "
                "operation's first one; a longer window survives a longer busy spell, a shorter "
                "one fails a stuck operation sooner.",
            ),
        ),
        default=(
            "120 s: long enough for Plex to get through the rescans that follow a batch "
            "write, while a stopped server costs an operation about two minutes, not one wait "
            "per request."
        ),
        interactions=(
            "Works with Busy-server attempts, which caps the sends of each read. Needs Plex "
            "integration. Not part of any preview or confirmation ID."
        ),
        when_to_change=(
            "Lengthen it if long post-write rescans still make syncs fail; shorten it, or set 0, "
            "when Plex operations should fail fast."
        ),
        safety=(
            "The window only limits read retries; writes to Plex are never retried by it. A "
            "batch's failed Plex step never rolls back its committed file writes and is reported "
            "with what to run again."
        ),
        example=(
            "With a short retry window, an unanswered check has only that much time to start "
            "its retries before it reports failure."
        ),
    ),
    "artist_unify_plex_sync_all_fields": SettingDetails(
        decides=(
            "When on, the Plex sync after each unification batch also sends every written file's "
            "title, date and artwork besides artist, album artist and album, so no second sync is "
            "needed. The unification from Library > Artist Names and its Undo both sync this way. "
            "The unification writes only artist and album-artist tags, but Plex re-adds a renamed "
            "file as a new item and re-groups album containers. The desktop, CLI, HTTP API and MCP "
            "read the same saved value."
        ),
        options=(
            on(
                "The sync sets every field Plex sync knows from each written file: title, "
                "track artist, album artist, album, date and artwork, so the re-added items "
                "and re-grouped albums get their date and cover back and no second Plex sync "
                "per batch is needed."
            ),
            off(
                "Only artist, album artist and album are synchronized; the albums can keep a "
                "missing date and stale artwork until another Plex sync covers the files."
            ),
        ),
        default=(
            "On: when the sync sets only the artist fields, nearly every file a unification "
            "batch writes still differs from Plex in date or artwork afterwards, and every batch "
            "needs a second full Plex sync."
        ),
        interactions=(
            "Applies only with Plex integration on and the unification's `synchronize_plex` "
            "(default on), in either Update mode. The sync follows Reconciliation and When "
            "media is blank, and its scan wait Wait while Plex indexes. The value is part of "
            "the unification preview's confirmation (`plex_sync_fields`), so changing it "
            "invalidates a pending unification confirmation ID; it is not part of the Full "
            "Auto preview."
        ),
        when_to_change=(
            "Keep it on. Turn it off only if these files' titles, dates or posters are edited by "
            "hand in Plex and a unification must leave them alone."
        ),
        safety=(
            "The files are the same either way (the unification changes only their artist and "
            "album-artist tags); every value sent to Plex comes from the file, and a failed "
            "sync never rolls back the committed write but reports the exact Plex sync to "
            "retry."
        ),
        example=(
            "When an artist rename makes Plex create a new track item, this option also "
            "supplies the file's title, date and cover."
        ),
    ),
    "plex_nightly_followup": SettingDetails(
        decides=(
            "During the overnight window, BeatNeat asks the server what changed "
            "and retries earlier updates that still need attention."
        ),
        options=(
            level("On", "Check what Plex added and retry unfinished automatic updates."),
            level("Off", "Wait for you to retry an unfinished automatic update."),
        ),
        default="On. The window or the server with write access checks during "
        "the saved overnight window when automatic Plex updates are enabled.",
        when_to_change="Turn it off if you prefer to start each retry from Activity or from the "
        "Plex notice.",
        safety="The check reads Plex first. A retry uses the configured library and affects Plex "
        "metadata and waiting history transfers.",
        interactions=(
            "Uses the saved overnight start and end times. A Plex update you paused waits for "
            "Continue. A file goes to Needs you after three nights of failed updates."
        ),
        example="If Plex was offline during an Apply, the overnight check can retry its waiting "
        "update after the server comes back.",
    ),
    "plex_scan_progress_wait_seconds": SettingDetails(
        decides=(
            "How long a batch's wait for Plex to index the files it renamed may go on past "
            "its five-minute bound: for as long as Plex indexed one more of the batch's files "
            "within this many seconds, up to Longest indexing wait. Only waits that watch the "
            "items Plex created since the batch began (one listing every 6 s) are extended: "
            "the artist-name unification's sync and its Undo, Full Auto's Plex lanes and the "
            "duplicate removals' sync of the kept copies, which read Plex's newest track "
            "before they write. A manual Plex sync and other waits keep the bound. The "
            "desktop, CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level(
                "0",
                "The five-minute bound stays: at it the sync stops waiting, resolves what Plex "
                "has indexed and may request its one full-library scan.",
            ),
            level(
                "1-900 s",
                "At the bound the wait goes on while Plex keeps indexing the batch's files; a "
                "higher value tolerates longer gaps between Plex's folder scans, a lower one "
                "gives up sooner when Plex stalls.",
            ),
        ),
        default=(
            "120 s: Plex runs a batch's folder scans one after another (2.5-6.5 s each), so a "
            "batch that renamed dozens of folders can reach the five-minute bound while Plex is "
            "visibly still working, and the sync would then ask for a full-library scan; two "
            "minutes without a newly indexed file is far longer than one folder scan takes."
        ),
        interactions=(
            "Longest indexing wait caps the extended wait; End the wait when Plex has scanned "
            "can end it earlier, and Scan a shared parent folder reduces the folder scans to "
            "wait for. Needs Plex integration; not part of any preview."
        ),
        when_to_change=(
            "Raise it if large unification or Full Auto batches still give up while Plex is "
            "indexing; set 0 to keep every scan wait at five minutes."
        ),
        safety=(
            "It only lengthens a wait: nothing more is sent to Plex and nothing is written, the "
            "wait still ends as soon as every file is indexed, and cancelling ends it at once."
        ),
        example=(
            "With a 120-second progress window, a batch file indexed 20 seconds ago can extend "
            "the wait for the remaining files."
        ),
    ),
    "plex_scan_wait_max_seconds": SettingDetails(
        decides=(
            "At the default 1800 s, a hundred renamed folders that Plex scans one after another "
            "have time to finish, while 300 s, the minimum, turns the extension off. It only "
            "matters for a wait that goes on past its five-minute bound: the artist-name "
            "unification's sync and its Undo, Full Auto's Plex lanes and the duplicate removals. "
            "The desktop, CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level(
                "300 s",
                "The minimum, equal to the five-minute bound: no wait goes on longer, which "
                "turns the extension off.",
            ),
            level(
                "301-7200 s",
                "An extended wait ends at this total at the latest, or earlier when Plex has "
                "indexed every file, makes no progress for Wait while Plex indexes seconds or "
                "reports its scan finished; higher values let very large batches finish "
                "indexing, lower ones bound a batch's time.",
            ),
        ),
        default=(
            "1800 s (30 minutes): enough for a batch with a hundred renamed folders, "
            "which Plex scans one after another, while a stuck scan is still bounded."
        ),
        interactions=(
            "Takes effect only while Wait while Plex indexes is above 0. End the wait when "
            "Plex has scanned can end a wait before it. Needs Plex integration; not part of "
            "any preview."
        ),
        when_to_change=(
            "Raise it if very large unification or Full Auto batches still stop waiting before "
            "Plex has indexed them; lower it to bound how long one batch may wait."
        ),
        safety=(
            "It only bounds a wait: nothing more is sent to Plex and nothing is written. When the "
            "wait ends without every file indexed, the sync resolves what Plex has and reports "
            "the rest for a retry."
        ),
        example=(
            "Even if Plex keeps indexing a large batch, a 30-minute maximum ends the extended "
            "wait at that bound."
        ),
    ),
    "plex_scan_end_on_activity": SettingDetails(
        decides=(
            "With it on, a wait also ends once Plex's activity list has shown no music-library "
            "scan for 6 s, instead of waiting for the refreshing flag a busy library keeps set for "
            "minutes. It applies to every sync's wait for Plex to index the files it changed (Plex "
            "sync, the folder sync, Full Auto's Plex lanes, the artist-name unification, the "
            "duplicates removal) and to Full Auto's re-grouping settle; the Artist-refresh wait "
            "still waits for the agent refresh. The desktop, CLI, HTTP API and MCP read the same "
            "saved value."
        ),
        options=(
            on(
                "While the flag is set the wait also reads the activity list and ends once no "
                "scan of the library has been listed for 6 s; a scan this batch requested that "
                "Plex has not listed yet counts as starting for up to 20 s. The list is trusted "
                "only after this running BeatNeat has seen Plex list a scan of the library; "
                "before that, or when the list fails, the flag decides. Reported as "
                "`scan_wait_activity_done_count`."
            ),
            off(
                "The refreshing flag alone decides when Plex has finished, so a wait can run to "
                "its bound although Plex is idle."
            ),
        ),
        default=(
            "On: a busy library keeps the refreshing flag set for minutes after its scans "
            "finished, so with the flag alone most batches wait out the whole 300 s bound while "
            "Plex is already idle."
        ),
        interactions=(
            "Wait while Plex indexes and Longest indexing wait stay the longest waits, and a "
            "wait still ends early once every file is indexed. Needs Plex integration; not "
            "part of any preview."
        ),
        when_to_change=(
            "Keep it on. Turn it off only if a Plex version reports scans wrongly and syncs "
            "verify too early."
        ),
        safety=(
            "It only decides when a wait stops; reading the activity list is a read, a brief "
            "gap between queued folder scans does not end the wait, and nothing is sent to Plex "
            "or written because of it."
        ),
        example=(
            "If Plex reports no music-library scan for the required settle interval, the wait "
            "can end and verification can report any missing tracks."
        ),
    ),
    "plex_scan_parent_min_siblings": SettingDetails(
        decides=(
            "Plex runs folder scans one after another, about 2.5 s each, so at the default 3 an "
            "artist whose albums changed together is scanned once rather than once per album. It "
            "applies to the folder scans of every sync: Plex sync, the folder sync, Full Auto's "
            "renamed lane, the artist-name unification and the duplicates removal. The desktop, "
            "CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level("0", "Off: each changed folder is scanned on its own."),
            level(
                "1-64",
                "When at least this many folders of one parent need a scan, and the sync scans "
                "two folders or more, the parent is scanned once instead; a merged parent can "
                "merge again with its own siblings. The parent must lie below a saved library "
                "root or the Windows music root and have at most Parent folder scan: subfolders "
                "subfolders. Lower values merge more often and make Plex re-read more unchanged "
                "folders; higher values merge only large groups.",
            ),
        ),
        default=(
            "3: an artist folder whose albums changed together is scanned once instead of once "
            "per album, while one or two changed albums keep their exact scans; each folder scan "
            "adds about 2.5 s to a sync."
        ),
        interactions=(
            "Works with Parent folder scan: subfolders. A Plex sync preview binds both values "
            "(`scan_parent_policy`), so changing them invalidates that confirmation ID; the "
            "folders the preview names stay the same. Merges are reported as "
            "`scan_parent_merges`. Needs Plex integration; not part of the Full Auto preview."
        ),
        when_to_change=(
            "Lower it when batches touch many albums of the same artists and syncs spend their "
            "time in folder scans; set 0 if Plex should scan only the changed folders."
        ),
        safety=(
            "A parent scan never reaches a saved library root, the Windows music root or a "
            "folder above them, and a parent that cannot be read or mapped keeps the folder "
            "scans; a scan only makes Plex re-read folders and never changes a file."
        ),
        example=(
            "With a threshold of three, three changed album folders under the same artist can "
            "qualify for a single scan of that artist's folder."
        ),
    ),
    "plex_scan_parent_max_subfolders": SettingDetails(
        decides=(
            "Direct subfolders are counted on the share when the sync executes, so under the "
            "default 40 an artist folder with 50 subfolders gets targeted scans of its changed "
            "albums. The desktop, CLI, HTTP API and MCP read the same saved value."
        ),
        options=(
            level(
                "2",
                "The smallest limit: only a parent with at most two subfolders is scanned "
                "instead, so parent scans stay minimal.",
            ),
            level(
                "3-500",
                "A parent with up to this many subfolders qualifies; higher values let an artist "
                "with many albums be scanned once, but Plex then also re-reads every unchanged "
                "subfolder of that parent.",
            ),
        ),
        default=(
            "40: large enough for an artist folder with many albums, small enough that "
            "a parent scan, which visits every subfolder, stays bounded."
        ),
        interactions=(
            "Used only while Scan a shared parent folder is above 0; a Plex sync preview "
            "binds both (`scan_parent_policy`), so changing either invalidates that "
            "confirmation ID. Needs Plex integration."
        ),
        when_to_change=(
            "Raise it when artists with large discographies still get one scan per album; lower "
            "it if parent scans of big folders keep Plex busy."
        ),
        safety=(
            "It can only prevent a parent scan, never widen one: the parent still stays below "
            "the saved library roots and the Windows music root, and an unreadable folder counts "
            "as too large."
        ),
        example=(
            "If the artist folder contains 50 subfolders and the cap is 40, Plex gets targeted "
            "scans of the changed albums."
        ),
    ),
    "plex_second_poster_recheck": SettingDetails(
        decides=(
            "Only Full Auto with Update mode Automatic reads it; when off, a poster Plex puts back "
            "after the one check, most often where a compilation's sleeve is the folder art, stays "
            "until the next sync. After a batch's Plex stage, Full Auto waits one settle delay (45 "
            "s), compares the posters with the files' embedded covers and re-uploads any Plex put "
            "back; this setting adds one more such check a delay later, because Plex re-analyses "
            "changed files in the background. The desktop, CLI, HTTP API and MCP read the same "
            "saved value."
        ),
        options=(
            on(
                "When the first delayed check converged or re-synchronized, the posters are "
                "checked again one settle delay later (shared with a second metadata round when "
                "there was one) and any poster that differs again is re-synchronized; reported "
                "as `plex_delayed_artwork_recheck.second_recheck`."
            ),
            off(
                "One delayed poster check; a poster Plex puts back after it stays until the next "
                "sync of the files."
            ),
        ),
        default=(
            "On: Plex can put a few posters back after the first delayed check, most often in "
            "folders whose folder art is a compilation's sleeve, and one more check and sync "
            "fixes them."
        ),
        interactions=(
            "Runs only in Full Auto with Plex integration on and Update mode Automatic. "
            "Folders whose compilation sleeve Compilation sleeves as folder art moved add "
            "their written tracks to the poster checks. It costs one more settle delay per "
            "batch that changed posters. Not bound into the Full Auto preview, so changing it "
            "leaves a pending confirmation ID valid."
        ),
        when_to_change=(
            "Keep it on for unattended batches; turn it off to save the extra delay when Plex "
            "posters already settle after one check."
        ),
        safety=(
            "Only the file's own embedded cover is uploaded, never to an album the track does "
            "not sit in (such tracks wait for a metadata re-sync), and no media file changes."
        ),
        example=(
            "If Plex restores an older poster after the first check, the next delayed check can "
            "spot and correct it."
        ),
    ),
    "plex_merge_sync_album_splits": SettingDetails(
        decides=(
            "Plex makes a new album for every track whose Album Artist or Album a sync edits. When "
            "on, the sync puts those tracks into one album again after its edits: the one the "
            "folder already had, if there is one. It can also merge an album that Plex had split "
            "before the sync. When off, each split is only reported, for the duplicate-album "
            "consolidation or Plex Web. Every interface reads it."
        ),
        options=(
            on(
                "The sync merges its own splits. An album that Plex had split before is merged "
                "too: Sync to Plex lists it and asks first. A sync that does not ask (the "
                "automatic update, Full Auto, Bulk Apply, a schedule) merges it only inside one "
                "folder. It holds an album whose files are in different folders, also when each "
                "disc has its own."
            ),
            off(
                "Nothing is merged; every split is reported (`merge_disabled`, skipped "
                "cohorts) for Plex album duplicates consolidate preview and confirmation or "
                "Plex Web."
            ),
        ),
        default=(
            "On: without the merge, one sync can leave an album split into many one-track "
            "containers, and Plex documents no edit that moves a track into an existing album."
        ),
        interactions=(
            "The duplicate-album keep-separate rules decide every group first. A Plex sync "
            "preview binds the value when it is off, so a changed value refuses that "
            "confirmation ID. The artist-name unification's own `merge_album_splits` argument "
            "still decides for its albums."
        ),
        when_to_change=(
            "Turn it off when you merge albums by hand in Plex Web or want to inspect every "
            "split first."
        ),
        safety=(
            "A sync that does not ask never merges two albums across folders: it holds them, and "
            "Activity names each one with the way to merge it (Tools > Plex and players > "
            "Duplicate albums). "
            "A sync that you confirm merges no album that its comparison did not list: one that "
            "Plex splits after the comparison is reported. Every merge is journaled and "
            "verified, and Activity names each merged album. Plex merges have no automatic Undo "
            "(Split Apart in Plex Web)."
        ),
        example=(
            "A sync leaves two Plex containers for the same album it just changed. With this "
            "on, it can join those containers after verification."
        ),
    ),
}
