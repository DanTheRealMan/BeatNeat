"""Explain the optional connection settings in Settings > Plex and media servers > Other media
servers."""

from __future__ import annotations

from beatneat import APP_NAME
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on


def _refresh_connection(name: str, mapping: str, refresh: str, *, example: str) -> SettingDetails:
    return SettingDetails(
        decides=f"Whether committed file changes trigger an update request to {name}. {refresh}",
        options=(
            on(f"BeatNeat requests a {name} update after work on a mapped music folder."),
            off(f"BeatNeat does not contact {name} after a write."),
        ),
        default="Off, with a blank address and no mappings. Each server is a separate opt-in.",
        interactions=(
            f"{mapping} Store the credential using the same server URL. "
            "The connection is specific to this computer and stays out of settings profiles. "
            "Choose Test beside the stored key to check it while this server is Enabled."
        ),
        example=example,
        when_to_change=(
            f"Set this up when {name} serves music that BeatNeat writes on this computer."
        ),
        safety=(
            "The request follows a committed write and leaves its backup and Undo available. "
            "Credentials stay in secure storage for the specified server address."
        ),
    )


DETAILS = {
    "media_server_jellyfin": _refresh_connection(
        "Jellyfin",
        "Map each BeatNeat folder to the corresponding Jellyfin server folder.",
        "Jellyfin receives the mapped paths and schedules its own refresh.",
        example=(
            "After a confirmed change renames a track, Jellyfin can receive a refresh request "
            "for the old and new mapped paths."
        ),
    ),
    "media_server_emby": _refresh_connection(
        "Emby",
        "Map each BeatNeat folder to the corresponding Emby server folder.",
        "Emby receives the mapped paths and schedules its own refresh.",
        example=(
            "After a confirmed tag write, Emby can receive an update request for the "
            "corresponding path on its host."
        ),
    ),
    "media_server_navidrome": SettingDetails(
        decides=f"Whether Navidrome scans its library after {APP_NAME} changes songs.",
        options=(
            on(f"{APP_NAME} asks for one quick scan a few seconds after the last change."),
            off(f"{APP_NAME} sends no requests to Navidrome."),
        ),
        default="Off, with a blank address and no mappings.",
        interactions=(
            "Create a player key in Navidrome 0.65.0 or later under Players & API keys, for the "
            "administrator account whose name you enter. Store the key, map each local folder to "
            "the library ID and optional folder, then save. A password stored by an earlier "
            "release goes on working until you store a key. Save approved album covers as files "
            "is off by default. Turn it on to include cover.jpg or cover.png in the preview for a "
            "mapped single-album folder."
        ),
        example=(
            "You correct 40 songs. 15 seconds after the last one, Navidrome scans once and shows "
            "the new tags."
        ),
        when_to_change=f"Enable this when Navidrome serves music that {APP_NAME} writes.",
        safety=(
            "The key stays in the operating system's credential store for the saved address. "
            "An address without HTTPS works for this computer and your home network only. "
            "Check connection reads the scanner's state and never starts a scan. The cover "
            "preview names the file and refuses an existing cover across supported extensions. "
            "Undo removes the verified image from that write."
        ),
    ),
    "media_server_lidarr": SettingDetails(
        decides=(
            "Whether BeatNeat can check Lidarr's tag-writing mode for folders the two "
            "applications share. Check Lidarr uses the saved connection and reports the result."
            " Choose Test beside the stored key to check it while Lidarr is Enabled."
        ),
        options=(
            on(
                "Check Lidarr reads the server's settings and reports whether Lidarr may write "
                "tags in a shared folder."
            ),
            off("BeatNeat does not contact Lidarr to check for overlapping tag writes."),
        ),
        default="Off, with a blank address and no mappings. Each server is a separate opt-in.",
        interactions=(
            "Map each BeatNeat folder to the corresponding Lidarr server folder and store "
            "the API key for that server URL. The connection stays out of settings profiles."
        ),
        when_to_change=(
            "Set this up when Lidarr manages music that BeatNeat also writes. Use Check Lidarr "
            "to see whether its tag-writing settings can affect the same files."
        ),
        safety=(
            "The check only reads Lidarr settings. Credentials stay in secure storage for the "
            "specified server address, and the check cannot change files or Lidarr settings."
        ),
        example=(
            "When both apps use the same album folder, Check Lidarr reports its current "
            "tag-writing mode so you can avoid overlapping edits."
        ),
    ),
}


# 0.8.63: JRiver Media Center, phase 1 "Keep up with moves".
DETAILS.update(
    {
        "media_server_jriver": SettingDetails(
            decides=(
                "Once an Apply has changed a file in a mapped folder, JRiver Media Center's "
                "library is brought along: the entry is pointed at the new name, and its "
                "history stays put. It reads and changes JRiver's "
                "library only through Media Network, never JRiver's database. Each change is "
                "shown in an exact preview, backed up and undoable. Field changes require a "
                "verified JRiver build. Store the Media Network user and password together for "
                "this address. Test checks the connection and suggests a folder mapping. Check "
                "JRiver reports read-only connections."
            ),
            options=(
                on(
                    "After a write in a mapped folder, JRiver's changes join the waiting list "
                    "or, under With each Apply, are sent at once."
                ),
                off("Nothing is read from JRiver or sent to it."),
            ),
            default=(
                "Off, with a blank address (shown as http://127.0.0.1:52199, JRiver's port on "
                "this computer), no user and no folders."
            ),
            interactions=(
                "Turn on Media Network in JRiver (Tools > Options > Media Network) with a user "
                "just for BeatNeat, enter that user here and store its password with "
                "Change. Pair each BeatNeat folder with the same folder as JRiver sees it, "
                "such as M:\\Music or \\\\NAS\\Music. Unmapped files are never sent. In "
                "JRiver's Auto-Import, set Fix broken links to No for the folders BeatNeat "
                "manages. JRiver takes Rating from the file's tags when it imports a folder, so "
                "a rating BeatNeat sets in JRiver can be replaced by JRiver's own "
                "Auto-Import. JRiver: Update mode decides when changes are sent. The connection "
                "stays on this computer and out of settings profiles."
            ),
            when_to_change=(
                "Turn it on when JRiver plays music that BeatNeat organizes. Use 127.0.0.1 "
                "rather than localhost when JRiver runs on this computer: it answers faster."
            ),
            safety=(
                "BeatNeat never sends a tag field and sends every change with JRiver's "
                '"don\'t touch the file" option, so JRiver never moves or retags a file because '
                "of it. A JRiver build without that option gets no field changes. JRiver's "
                "library delete is only used for a removed duplicate copy's old entry, never "
                "with a mode that deletes or recycles a file, and it waits until your JRiver "
                "build is verified. The file write itself is never held back or undone because "
                "JRiver is closed: its changes wait. Plain HTTP is accepted only for private "
                "addresses, and the password is kept in the system's secure store."
            ),
            example=(
                "After Apply renames 01 - Song.mp3 to 01 - Song (Remastered).mp3, JRiver's entry "
                "is pointed at the new name and keeps its 4 stars, 37 plays and its playlist "
                "places."
            ),
        ),
        "jriver_update_mode": SettingDetails(
            decides=(
                "When JRiver's changes are sent after BeatNeat renames, moves or rewrites files."
            ),
            options=(
                choice(
                    "on_request",
                    "On request",
                    "The changes wait. Home shows how many; Send waiting changes in Settings "
                    "shows their exact preview and sends them.",
                ),
                choice(
                    "with_apply",
                    "With each Apply",
                    "For a verified JRiver build, BeatNeat reads JRiver after each write. "
                    "It sends the journaled lines. The receipt lists the changes and their Undo. "
                    "A Duplicates removal never waits for JRiver: its changes join the waiting "
                    "list and go with the next send.",
                ),
            ),
            default=(
                "On request, until the check on a real JRiver install passes. Then With each "
                "Apply is recommended."
            ),
            interactions="Used when JRiver Media Center is on.",
            when_to_change="Choose With each Apply once JRiver's real-install check has passed.",
            safety=(
                "Either way each entry is read again just before its change, refused when it "
                "changed since the preview, backed up and read back, and Undo restores it."
            ),
            example=(
                'On request: after a batch of renames, Home shows "JRiver: 12 changes waiting" '
                "until you send them."
            ),
        ),
        "jriver_moved_files": SettingDetails(
            decides=(
                "After an Apply gives a file a new name or folder, this picks how JRiver's "
                "library learns of it."
            ),
            options=(
                choice(
                    "point",
                    "Point the entry at the new file",
                    "The entry keeps its key, every JRiver field, its history and its playlist "
                    "places. When JRiver already made a new entry, the rating and plays go to "
                    "it; when the old entry is gone, they come from the copy of ratings and "
                    "plays.",
                ),
                choice(
                    "import_and_carry",
                    "Import the new file and carry its history",
                    "The new file alone is imported and the new entry gets the old one's "
                    "rating, plays and last-played time (and your own fields, by JRiver: "
                    "History to carry). The old entry stays.",
                ),
                choice(
                    "report",
                    "Report only",
                    "Nothing is sent for moved files; the preview lists them.",
                ),
            ),
            default="Point the entry at the new file: nothing JRiver knows about it is lost.",
            interactions=(
                "Used when JRiver Media Center is on. A JRiver build without the \"don't touch "
                "the file\" option gets no entry changes (only a file it doesn't list yet is "
                "imported), and the history is reported."
            ),
            when_to_change=(
                "Choose it when JRiver's Auto-Import adds moved files itself. Keep JRiver's "
                "changes On request, and send them after it has listed the new files."
            ),
            safety=(
                'A file-name change is sent only with the "don\'t touch the file" option, so '
                "JRiver never moves or retags the file itself."
            ),
            example=(
                "A song moved from Artist\\Album to Artist\\Album (Deluxe): pointing keeps its "
                "place in your JRiver playlists."
            ),
        ),
        # 0.8.64 (JRiver phase 2).
        "jriver_history_to_carry": SettingDetails(
            decides=(
                "When an old entry's history goes to another entry (a moved file that couldn't be "
                "pointed over, or a removed duplicate copy's), this chooses between history only "
                "and history plus your own fields."
            ),
            options=(
                choice(
                    "history",
                    "Rating, plays and last played",
                    "Rating, Number Plays and Last Played go across, by Duplicate copies: user "
                    "data's rating and play-count choices for a removed copy.",
                ),
                choice(
                    "also_own_fields",
                    "Also my own JRiver fields",
                    "The fields named in JRiver: My own fields go across too, each only into "
                    "a field the receiving entry leaves empty.",
                ),
            ),
            default=(
                "Rating, plays and last played: your own fields stay out until you ask for them."
            ),
            interactions=(
                "Used when JRiver Media Center is on. Also my own JRiver fields uses JRiver: "
                "My own fields."
            ),
            when_to_change="Choose it when you keep notes of your own in JRiver fields you made.",
            safety=(
                "An own field is written only when JRiver's own field list has it and does not "
                "save it in file tags, and never one of JRiver's standard fields or a tag field. "
                'Each field goes in its own request with the "don\'t touch the file" option, '
                "is read back, and Undo restores it."
            ),
            example=(
                'Your own field "Where bought" says "a record fair" on the removed MP3; the kept '
                "FLAC's is empty, so it gets that value."
            ),
        ),
        "jriver_own_fields": SettingDetails(
            decides=(
                "Names the fields that go along when JRiver: History to carry includes your own: "
                "each must be one JRiver lists and keeps out of file tags."
            ),
            options=(
                level(
                    "One field name per line",
                    "Names of fields you made in JRiver, each named once, at most 16.",
                ),
                level("Empty (default)", "No own field is carried."),
            ),
            default="Empty: no own field is carried until you name one.",
            interactions=(
                "Used when JRiver: History to carry is Also my own JRiver fields. The preview "
                "says which names JRiver refused, and why."
            ),
            when_to_change=(
                "Name the fields you made in JRiver's Manage Library Fields, one per line."
            ),
            safety=(
                "A name JRiver's field list lacks, a field JRiver saves in file tags (or doesn't "
                "say), a field JRiver doesn't mark as one you made, and any of JRiver's standard "
                "fields are refused. A new field you make in JRiver is saved in file tags by "
                "default, so it is refused until you untick Save in file tags in JRiver's Manage "
                "Library Fields. Checked again before every send and every Undo. Verified on "
                "JRiver MC 34.0.71: such a field written on its own leaves the file alone."
            ),
            example="Where bought, Mood notes",
        ),
        "jriver_old_entries": SettingDetails(
            decides=(
                "After a duplicate removal, once the removed copy's history reached the kept "
                "copy, this decides whether its broken old entry leaves JRiver's library or stays."
            ),
            options=(
                choice("keep", "Keep it", "The old entry stays in JRiver as a broken link."),
                choice(
                    "remove",
                    "Remove it after the history is carried",
                    "The old entry is removed from JRiver's library, by its key and without a "
                    "delete mode, so no file is touched (verified on JRiver MC 34.0.71). On any "
                    "other build this step waits until it is verified on a real install; until "
                    "then the preview lists it as waiting.",
                ),
            ),
            default=(
                "Keep it: every new kind of change to JRiver's library is yours to turn on. "
                "Remove is verified on JRiver MC 34.0.71; on another build it waits until that "
                "build is verified on a real install."
            ),
            interactions=(
                "Used when JRiver Media Center is on and Duplicate copies: user data is not Off."
            ),
            when_to_change="Choose Keep to tidy JRiver's library yourself.",
            safety=(
                "Removed only when the copy went to the recovery folder, its file is no longer at "
                "that path, its history was carried and verified, the entry still holds what the "
                "preview saw, and no static playlist holds it. Its values are backed up first; "
                "Undo, once the copy is restored, gives JRiver's new entry that history again."
            ),
            example=(
                "A removed MP3's entry, its 10 plays now on the kept FLAC, leaves JRiver's library."
            ),
        ),
        "media_server_history_copy": SettingDetails(
            decides=(
                "Whether BeatNeat keeps a read-only copy of JRiver's ratings, plays and "
                "last-played times for your mapped folders, and how often it refreshes it."
            ),
            options=(
                choice("daily", "Daily at 03:00", "The background server copies them each night."),
                choice("weekly", "Weekly", "The copy is refreshed on Sundays at 03:00."),
                choice("off", "Off", "No copy is kept."),
            ),
            default=(
                "Daily at 03:00. JRiver's Fix broken links can remove an entry with its history "
                "before BeatNeat reaches it; the copy still has it."
            ),
            interactions=(
                "Used when JRiver Media Center is on, by the background server. Copy now runs "
                "it at once. A carry uses the copy only when JRiver's own entry is gone."
            ),
            when_to_change="Choose Weekly or Off for a library you rarely play in JRiver.",
            safety=(
                "The copy only reads JRiver. It is a long job with Pause, Stop and Continue, "
                "and only the newest two copies are kept."
            ),
            example=(
                "JRiver removed a moved song's old entry overnight. The new entry still gets "
                "its 4 stars and 37 plays from last night's copy."
            ),
        ),
        "media_server_request_pace": SettingDetails(
            decides="How many requests a second BeatNeat sends to JRiver.",
            options=(
                level("5 per second", "Gentle, for a busy computer that plays music."),
                level("20 per second", "Leaves room for playback on most computers."),
                level("50 per second", "Faster checks and copies of a large library."),
            ),
            default="20 per second. JRiver handles far more, so playback keeps room.",
            interactions="Used when JRiver Media Center is on, for every request.",
            when_to_change="Lower it if JRiver stutters during playback while BeatNeat works.",
            safety="The pace changes only speed; every check and backup stays the same.",
            example="At 20 per second, a check of 2,000 folders takes under two minutes.",
        ),
        "media_server_trusted_certificates": SettingDetails(
            decides=(
                "The exact HTTPS identity that JRiver's own port 52200, Kodi's web server or "
                "Navidrome must show before any request goes ahead. BeatNeat pins that "
                "exact certificate by its SHA-256 fingerprint, never a certificate authority."
            ),
            options=(
                level(
                    "None",
                    "HTTPS addresses need a certificate the system trusts. Plain HTTP stays "
                    "available for private addresses.",
                ),
                level(
                    "A trusted certificate",
                    "Requests to that address go ahead only when it shows that exact, valid "
                    "certificate. Show displays its fingerprint, subject, names and dates; "
                    "Remove forgets it.",
                ),
            ),
            default=(
                "None: an HTTPS address needs a certificate the system trusts until you trust one."
            ),
            interactions=(
                "Test shows an untrusted certificate's fingerprint, subject and dates and "
                "offers Trust this certificate. For Navidrome, Check connection then offers "
                "Show certificate. When it was issued for another name than the "
                "address, the dialog says so and trusting it accepts that name. Stays on this "
                "computer and out of settings profiles."
            ),
            when_to_change=(
                "Trust the certificate of JRiver, Kodi or Navidrome when you connect over HTTPS "
                "from another computer. Remove it when you change or renew it, then trust the "
                "new one."
            ),
            safety=(
                "If the certificate ever changes or expires, every request is refused with a "
                "plain message until you review and trust the new one. Host names are still "
                "checked unless you approved another name."
            ),
            example=(
                "JRiver on the laptop answers https://192.168.1.20:52200 with its own "
                "certificate; after Test and Trust, BeatNeat connects only while that "
                "certificate stays the same."
            ),
        ),
    }
)


# 0.8.63: Kodi, phase 1 "Keep up with moves".
DETAILS.update(
    {
        "media_server_kodi": SettingDetails(
            decides=(
                "The Kodi devices listed here are followed up after an Apply changes a file in "
                "a mapped folder. Kodi forgets a moved file's history at its next scan, so "
                "BeatNeat scans the changed folders itself, one at a time, and gives each moved "
                "file's new song its rating, plays and last-played time back. It talks to Kodi "
                "only through Kodi's web server (JSON-RPC), never Kodi's database. Each change "
                "is shown in an exact preview, backed up and undoable. Test checks the address, "
                "the version and the web-server user and suggests a folder mapping; Check Kodi "
                "compares Kodi's library with BeatNeat's, read-only. Each device's Kodi: "
                "Playlist folder lets Kodi's saved playlists follow the same changes, as files."
            ),
            options=(
                level(
                    "No device",
                    "Nothing is read from Kodi or sent to it. This is the default.",
                ),
                level(
                    "One or more devices",
                    "Add device names each Kodi device, with its own Enabled switch, address, "
                    "web-server user and folders. After a write in a mapped folder, each enabled "
                    "device's changes join the waiting list or, under With each Apply, are sent "
                    "at once.",
                ),
                level(
                    "A device with a Kodi: Playlist folder",
                    "The .m3u and .m3u8 playlists in that folder follow renames, moves, "
                    "conversions and duplicate removals with the library's own playlist files: "
                    "each entry is read as Kodi names the file, through the device's folders, "
                    "and a changed entry keeps Kodi's form. The preview lists each changed line, "
                    "the playlist is backed up, and Undo or a restore puts it back. Blank: Kodi's "
                    "playlist files are only reported.",
                ),
            ),
            default=(
                "No device. A new device starts off, with a blank address (shown as "
                "http://<device>:8080, Kodi's web-server port), the user kodi, no folders and a "
                "blank Kodi: Playlist folder."
            ),
            interactions=(
                "In Kodi, open Settings > Services > Control and turn on Allow remote control "
                "via HTTP, with Require authentication, a user and a password just for "
                "BeatNeat. Enter that user here and store its password with Change. Pair each "
                "BeatNeat folder with the same folder as Kodi names it, such as "
                "smb://nas/Music/ or nfs://nas/Music/ on a TV box, or a drive path on a "
                "computer. Unmapped files are never sent. Keep Kodi's Update library on startup "
                "off. Devices that share one MySQL or MariaDB library are recognised and "
                "written through the first one only; each still gets its own cover refresh. "
                "Kodi: Playlist folder is Kodi's music playlist folder, when reachable from this "
                "computer: a Windows Kodi's %APPDATA%\\Kodi\\userdata\\playlists\\music (the "
                "Store build keeps it under its package's LocalCache\\Roaming\\Kodi), or a "
                "LibreELEC box's shared Userdata folder. It works with Update playlist files "
                "when BeatNeat moves or removes files, and Check Kodi says whether it is set, "
                "reachable and has playlists. The devices stay on this computer and out of "
                "settings profiles."
            ),
            when_to_change=(
                "Add a device when Kodi plays music that BeatNeat organizes. Set its Kodi: "
                "Playlist folder when you keep saved playlists in Kodi."
            ),
            safety=(
                "BeatNeat never sends a tag field to Kodi and never anything that deletes a "
                "file; Kodi itself never writes tags into music files. A scan is never asked "
                "for while Kodi is scanning, because Kodi would stop its own scan. The file "
                "write is never held back or undone because Kodi is closed: its changes wait. "
                "Kodi checks the password on every request, so plain HTTP is accepted only for "
                "private addresses, and the password is kept in the system's secure store. "
                "Kodi's other remote-control port, which has no password, is never used. Kodi's "
                "smart playlists are never edited: one whose rule names a moved file is "
                "reported. A playlist that holds an entry with a password in its address is "
                "never changed or copied, and the entry is never shown. With Kodi: Playlist "
                "folder blank or out of reach, nothing in it is read or written, and the preview "
                "says Kodi's playlist files weren't checked and why."
            ),
            example=(
                "After Apply moves 01 - Song.mp3 from Artist\\Album to Artist\\Album (Deluxe), "
                "Kodi scans both folders and the new song gets back its 8 points, 37 plays and "
                "its last-played time. With a Kodi: Playlist folder, its Evening.m3u then names "
                "smb://nas/Music/Artist/Album (Deluxe)/01 - Song.mp3."
            ),
        ),
        "kodi_update_mode": SettingDetails(
            decides=(
                "When Kodi's changes are sent after BeatNeat renames, moves or rewrites files."
            ),
            options=(
                choice(
                    "on_request",
                    "On request",
                    "The changes wait. Home shows how many; Send waiting changes in Settings "
                    "shows their exact preview and sends them.",
                ),
                choice(
                    "with_apply",
                    "With each Apply",
                    "For a verified Kodi build, BeatNeat reads Kodi after each write. "
                    "It sends the journaled lines. The receipt lists the changes and their Undo. "
                    "A Duplicates removal never waits for Kodi, scans included: its changes join "
                    "the waiting list and go with the next send.",
                ),
            ),
            default="On request. Changes wait until you send them from Settings.",
            interactions="Used when a Kodi device is on.",
            when_to_change=(
                "With each Apply is available on Kodi 22.0 releasecandidate with interface "
                "13.2000.0. On other builds, send waiting changes on request."
            ),
            safety=(
                "Either way each moved song's history is journaled in the preview, each new "
                "song is read again just before its change, backed up and read back, and Undo "
                "restores it."
            ),
            example=(
                'On request: after a batch of renames, Home shows "Kodi: 12 changes waiting" '
                "until you send them."
            ),
        ),
        "kodi_scan_old_folders": SettingDetails(
            decides=(
                "After a move, a second scan of the folder the file left removes its stale "
                "song right away instead of at Kodi's next Clean."
            ),
            options=(
                on(
                    "Kodi scans the new folder and the old one, when it still exists on this "
                    "computer. The old song's history is carried first."
                ),
                off(
                    "Kodi scans the new folder only. The old song stays in Kodi until a Clean "
                    "from Tools removes it."
                ),
            ),
            default="On, like Plex's Rescan the folders moved files left.",
            interactions="Used when a Kodi device is on. A rename within one folder scans it once.",
            when_to_change="Turn it off if you prefer to remove old songs with Clean yourself.",
            safety=(
                "The old song's rating and plays are journaled in the preview before any scan, "
                "so the scan never loses them."
            ),
            example="A song moved out of Album: Kodi scans Album too, and its old song is gone.",
        ),
        "kodi_carry_history": SettingDetails(
            decides=(
                "Whether a moved or renamed file's new song in Kodi gets the old song's rating, "
                "plays and last-played time."
            ),
            options=(
                choice(
                    "carry",
                    "Carry them to the new song",
                    "The new song keeps its own rating when its tags give it one; otherwise it "
                    "gets the old one. Plays are added and the later last-played time is kept.",
                ),
                choice(
                    "off",
                    "Off",
                    "Moved files are only scanned. Kodi starts their history afresh, and the "
                    "preview lists what was not carried.",
                ),
            ),
            default="Carry them to the new song: Kodi forgets a moved file's history otherwise.",
            interactions=(
                "Used when a Kodi device is on. When Kodi's old song is already gone, the "
                "history comes from the copy of ratings and plays."
            ),
            when_to_change="Turn it off if you don't keep ratings or plays in Kodi.",
            safety=(
                "Only the rating, plays and last played are sent, never a tag field, each read "
                "back, with Undo."
            ),
            example="A renamed song with 37 plays keeps 37 plays in Kodi.",
        ),
        "kodi_rating_field": SettingDetails(
            decides=(
                "Where a carried rating lands in Kodi, and which one a Check and the copy read: "
                "your own stars or the scraped value."
            ),
            options=(
                choice(
                    "userrating",
                    "User rating",
                    "Your own rating, from 1 to 10. Kodi also reads it from file tags.",
                ),
                choice(
                    "rating",
                    "Rating",
                    "The rating Kodi fills from scrapers or imports.",
                ),
            ),
            default="User rating, your answer: it is your own rating.",
            interactions=(
                "Used when a Kodi device is on. One star equals two points; an odd value rounds "
                "to the nearest star, a half rounding up, wherever BeatNeat shows it in stars."
            ),
            when_to_change="Choose Rating only when your Kodi keeps your ratings there.",
            safety="Either way only that one field is written, and it is read back.",
            example="A user rating of 7 shows as 4 stars and stays 7 in Kodi.",
        ),
        "kodi_clean": SettingDetails(
            decides=(
                "Kodi's Clean drops every song whose file Kodi can't find, with its history; "
                "this decides whether Tools > Plex and players > Media servers offers it."
            ),
            options=(
                choice(
                    "on_request",
                    "On request",
                    "Tools > Plex and players > Media servers > Kodi > Clean library lists the "
                    "songs it would remove "
                    "and runs it when you confirm. It is refused while a mapped folder or a Kodi "
                    "music source is not reachable, or while Kodi lists songs outside your mapped "
                    "folders.",
                ),
                choice("never", "Never", "Clean is refused, even from Tools."),
            ),
            default="On request. Clean never runs on its own.",
            interactions=(
                "Used when a Kodi device is on. A device that shares its library with an "
                "earlier one is cleaned through that one."
            ),
            when_to_change="Choose Never if you clean Kodi's library only in Kodi itself.",
            safety=(
                "Everything is checked again just before Clean is sent; the songs' ratings and "
                "plays are journaled first. Kodi can't put removed songs back, so there is no "
                "Undo."
            ),
            example="After a reorganization, Clean removes 12 songs whose old files are gone.",
        ),
        "kodi_refresh_covers": SettingDetails(
            decides=(
                "Whether Kodi drops the cached copy of a replaced cover. A new picture needs "
                "a folder scan."
            ),
            options=(
                on(
                    "The preview lists the cached pictures to drop. Kodi can then show "
                    "their replacements."
                ),
                off("Kodi keeps showing the cover it cached until its own cache expires."),
            ),
            default="On, your answer: Kodi never rechecks an embedded cover once cached.",
            interactions=(
                "Used when a Kodi device is on, for every enabled device, a device sharing a "
                "library included. Refresh replacements in Tools > Plex and players > Media "
                "servers > Kodi > Cached "
                "pictures. For new pictures use More > Scan saved folders in Kodi after saving in "
                "Album covers there."
            ),
            when_to_change="Turn it off if Kodi does not show your covers.",
            safety=("Only Kodi's cache changes. The picture files stay in place."),
            example="After you replace a front cover, a refresh lets Kodi show that replacement.",
        ),
    }
)

# 0.8.63: the shared rows now cover Kodi too.
DETAILS["media_server_history_copy"] = SettingDetails(
    decides=(
        "How often the background server reads each connected program's history (stars, "
        "play counts, last played) into its own table, so a later carry still has it."
    ),
    options=(
        choice("daily", "Daily at 03:00", "The background server copies them each night."),
        choice("weekly", "Weekly", "The copy is refreshed on Sundays at 03:00."),
        choice("off", "Off", "No copy is kept."),
    ),
    default=(
        "Daily at 03:00. JRiver's Fix broken links or a Kodi scan at start-up can drop an entry "
        "with its history before BeatNeat reaches it; the copy still has it."
    ),
    interactions=(
        "Used when JRiver Media Center or a Kodi device is on, by the background server. Copy "
        "now runs it at once. A Kodi library shared by several devices is copied once. A carry "
        "uses the copy only when the program's own entry is gone."
    ),
    when_to_change="Choose Weekly or Off for a library you rarely play in JRiver or Kodi.",
    safety=(
        "The copy only reads the programs. It is a long job with Pause, Stop and Continue, and "
        "only the newest two copies are kept."
    ),
    example=(
        "JRiver removed a moved song's old entry overnight. The new entry still gets its 4 "
        "stars and 37 plays from last night's copy."
    ),
)
DETAILS["media_server_request_pace"] = SettingDetails(
    decides=(
        "The limit on calls a second to each program while a Check, a copy or a send runs, so "
        "playback on that computer or device keeps room."
    ),
    options=(
        level("5 per second", "Gentle, for a busy computer or a small TV box that plays music."),
        level("20 per second", "Leaves room for playback on most devices."),
        level("50 per second", "Faster checks and copies of a large library."),
    ),
    default="20 per second. Both programs handle more, so playback keeps room.",
    interactions="Used when JRiver Media Center or a Kodi device is on, for every request.",
    when_to_change="Lower it if playback stutters while BeatNeat works.",
    safety="The pace changes only speed; every check and backup stays the same.",
    example="At 20 per second, a check of 2,000 folders takes under two minutes.",
)
