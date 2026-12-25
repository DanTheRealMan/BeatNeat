"""Explanations of Settings > Integrations: the Plex artist repair and merge, and automation
access (the API and playback tokens, the playback bridge and the desktop's take-over)."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

DETAILS: dict[str, SettingDetails] = {
    "plex_artist_repair_lock_titles": SettingDetails(
        decides=(
            "Whether a title BeatNeat sets on a Plex artist item is locked in Plex. The "
            "Plex artist repair (Plex artists repair preview and confirmation, Plex artist "
            "items, Preview) reads it for every title it sets, with the sort title it sets "
            "beside it, and the duplicate-artist merge (Plex artists merge preview and "
            "confirmation, Merge duplicate items) reads it when it then sets the canonical "
            "spelling on the item the others merged into; the audit (Plex artists check) "
            "plans with it too. Desktop, CLI, HTTP API and MCP read the same saved setting; "
            "the settings update saves it."
        ),
        options=(
            on(
                "The title (and a sort title set with it) is sent with Plex's field lock, so the "
                "online agent keeps it on its next refresh. A later repair of the same item treats "
                "a lock its own last repair set as its own and may set the title again.",
            ),
            off(
                "The title and sort title are set unlocked (a lock this tool set earlier is "
                "cleared), and the online agent may rename the item again on a refresh; for an "
                "agent-matched item the preview says so. Everything else the repair and the merge "
                "do is unchanged.",
            ),
        ),
        default=(
            "On: Plex's online agent renames artist items to its own styling (a Jay-Z item "
            "becomes an upper-case JAY-Z with a diaeresis on the Y while every file is tagged "
            "Jay-Z), and an unlocked title a repair sets would be renamed back on the agent's next "
            "refresh."
        ),
        interactions=(
            "Plex artist items needs Plex integration on, a music library selected and the "
            "path mapping set. The spelling a repair sets is the artist-name authority's: "
            "your override first, then Artist name spelling. With Wrong agent matches on, an "
            "item named after another act's tracks loses the agent match that named the other "
            "act, and the lock is what keeps the new title. The value is bound into repair "
            "and merge previews, so changing it invalidates a pending confirmation."
        ),
        when_to_change=(
            "Turn it off only if Plex's agent should keep styling artist names its own way after a "
            "repair; keep it on so titles stay as BeatNeat spells the artist."
        ),
        safety=(
            "Whatever the value, a title locked in Plex Web is never overwritten (a repair "
            "refuses the item with `title_locked`; a merge leaves the title), every repair is "
            "previewed, confirmed, journaled and verified by reading Plex again, and Plex "
            "artists repair undo puts back the previous title, sort title and their locks. No "
            "media file and no library-wide Plex preference is changed."
        ),
        example=(
            "After a confirmed repair sets the artist title to Alder Lane, locking it helps "
            "retain that title when the Plex agent refreshes."
        ),
    ),
    "plex_artist_repair_unmatch_contradicting": SettingDetails(
        decides=(
            "When on, the Plex artist repair first removes the online agent match of an item such "
            "as Dan O'Day holding only Alan O'Day's Undercover Angel, keeping its albums and "
            "tracks, then sets the canonical title. That match names the other act, with its "
            "poster, biography and genres. An item whose act already has an item gets its tracks "
            "re-filed there instead, and a title that is another spelling of the same act keeps "
            "its match. Desktop, CLI, HTTP API and MCP read the same saved setting."
        ),
        options=(
            on(
                "The repair first removes the agent match (Plex's unmatch: the poster, biography "
                "and genres go, the albums and tracks stay), then sets the canonical title, locked "
                "as Plex artist repair decides. When a fresh read of Plex does not show the "
                "unmatch, the item stops before its title changes. Undo matches the item to the "
                "same guid again (Plex Web's Fix Match).",
            ),
            off(
                "The agent match, its poster and its biography stay and only the title is set; the "
                "preview says the match is kept. The item then shows the right name with the other "
                "act's poster and biography.",
            ),
        ),
        default=(
            "On: the match is wrong for the tracks the item holds, and keeping it leaves the "
            "other act's poster and biography on the renamed item."
        ),
        interactions=(
            "Plex artist repair decides whether the new title is locked; with the match kept "
            "and the title unlocked, the agent can rename the item again on its next refresh. "
            "With Joint credits set to re-file, an item holding only a joint credit's tracks "
            "is treated as another act's item, so this setting applies to it too. The value "
            "is bound into the repair preview."
        ),
        when_to_change=(
            "Turn it off when you prefer to correct wrong matches yourself in Plex Web (Fix Match "
            "to the right artist) and only want the title corrected here."
        ),
        safety=(
            "Various Artists (and Unknown Artist) is never unmatched, nor is an item that "
            "also lists tracks that are not inventory files. Every unmatch is previewed, "
            "confirmed, journaled before its Plex request and undone by Plex artists repair "
            "undo; no media file changes."
        ),
        example=(
            "An item holds only Alder Lane tracks but its agent match points to another act. "
            "This option removes that match before the rename."
        ),
    ),
    "plex_artist_repair_refile_tracks": SettingDetails(
        decides=(
            "When on, the Plex artist repair re-files a track under its tagged artist and album, "
            "in Plex only, keeping its rating key, play count, rating and playlist entries, and "
            "verifies it by reading Plex again. It applies to an item holding only another act's "
            "tracks when an item is already named for that act, to an item whose title is another "
            "credit or spelling of its act when another item already holds that act (re-filed "
            "there instead of naming a second item after it), to the other acts' tracks in an item "
            "shared by several acts (class `mixed`), and to a stray item titled Various Artists "
            "that holds no Various Artists track. Desktop, CLI, HTTP API and MCP read the same "
            "saved setting."
        ),
        options=(
            on(
                "Each such track is moved through Plex's reparenting fields (album artist and "
                "album, ASCII punctuation as Plex sync sends them; Plex creates the artist or "
                "album when missing). The track keeps its Plex item: rating key, play count, "
                "rating and playlist entries. A track without an album tag is skipped "
                "(`album_missing`). Where each track landed is verified by reading Plex "
                "again; a track Plex's agent files back is reported "
                "(`refiled_tracks_still_here`, outcome `unverified`) and not retried.",
            ),
            off(
                "No track is moved: an item whose repair is a re-file is only reported "
                "(`refile_disabled`) and stays as it is. In an item shared by several acts the "
                "title can still be set to the canonical spelling of its main act; the other acts' "
                "tracks stay.",
            ),
        ),
        default=(
            "On: Plex files tracks by their album-artist tag, so a track listed under another "
            "act disagrees with its own file, and moving it by its tags is what Plex sync "
            "does for a written file."
        ),
        interactions=(
            "Joint credits decides whether a joint credit's tracks count as another act's; "
            "re-filing them needs this setting on. When the act has no item of its own, the "
            "item is renamed instead, as Wrong agent matches and Plex artist repair decide. "
            "Tracks Plex files in the real Various Artists container are not this repair's: "
            "the misfiled-tracks list lists them and Plex sync re-files them. The value is "
            "bound into the repair preview."
        ),
        when_to_change=(
            "Turn it off when you only want titles and agent matches corrected, or when you "
            "fix the tags first and let Plex sync re-file the written files."
        ),
        safety=(
            "Re-filing changes Plex only: no file is written, renamed or moved. Undo does not move "
            "re-filed tracks back (their tags name the artist they are now under); the journal "
            "keeps each track's previous album and artist rating keys. Every re-file is previewed, "
            "confirmed, journaled and verified."
        ),
        example=(
            "If Plex files Alder Lane tracks under a distinct artist, a confirmed repair can "
            "refile them under the artist and album in their tags."
        ),
    ),
    "plex_artist_repair_joint_credits": SettingDetails(
        decides=(
            "How the Plex artist repair (Plex artists repair preview and confirmation, and "
            "the plans Plex artists check shows) treats tracks credited to a joint credit "
            "that shares an act with the item's title: 'Lil Peep & XXXTENTACION' under 'Lil "
            "Peep', 'Neil Young & Crazy Horse' under 'Neil Young' (a joint credit joins acts "
            "with '&', 'and', ',' or '/'). Plex files a collaboration under one of its acts, "
            "so such a track is not plainly misfiled. Desktop, CLI, HTTP API and MCP read the "
            "same saved setting."
        ),
        options=(
            choice(
                "leave",
                "Leave them under the shared act",
                "The tracks stay where Plex files them. An item holding only such tracks is not "
                "repaired (`joint_credit`: change the tags to change it); in an item shared with "
                "other acts they stay while the other acts' tracks are re-filed and the title may "
                "still be set. For example, a Jay-Z item keeps its 'JAY-Z & Linkin Park' track.",
            ),
            choice(
                "refile",
                "Re-file them by their tags",
                "They are treated like any other act's tracks. In an item shared with other acts "
                "they are re-filed by their tags (album artist and album). An item holding only "
                "such tracks has them re-filed into the item already named for the joint credit, "
                "or, when there is none, is itself renamed after the joint credit like an item "
                "holding another act's tracks (its agent match removed as Wrong agent matches "
                "decides).",
            ),
        ),
        default=(
            "Leave: a collaboration under one of its acts is how Plex groups tracks, and a joint "
            "credit is a difference for the tags to settle rather than for a Plex repair. "
            "Re-filing would move an act's collaborations into Plex artists of their own."
        ),
        interactions=(
            "Re-filing needs Other acts' tracks on; renaming an item after a joint credit "
            "follows Wrong agent matches and Plex artist repair. How the album-artist tag "
            "itself reads is the artist-name unification's (Library > Artist Names). The "
            "value is bound into the repair preview."
        ),
        when_to_change=(
            "Choose Re-file when each collaboration should be its own Plex artist, as its "
            "album-artist tag names it; keep Leave when collaborations should stay with the act "
            "Plex filed them under."
        ),
        safety=(
            "Either way only Plex changes: no tag or file is written, every step is previewed, "
            "confirmed, journaled and verified, and Undo puts back titles, locks and agent matches "
            "(re-filed tracks stay where their tags file them)."
        ),
        example=(
            "A track credited to Alder Lane & Rowan Hill is filed under Alder Lane. Choose "
            "Leave to keep that shared credit there."
        ),
    ),
    "plex_artist_merge_require_canonical_tags": SettingDetails(
        decides=(
            "When on, a duplicate with even one track tagged under another spelling is refused and "
            "stays separate, naming up to ten spellings found, while the artist's other duplicates "
            "still merge. Read by the merge (Plex artists merge preview and confirmation, Plex "
            "artist items, Merge duplicate items) and the merge plans Plex artists check shows; "
            "the artist-name unification writes the tags and merges by its own rule. Desktop, "
            "CLI, HTTP API and MCP read the same saved setting."
        ),
        options=(
            on(
                "A duplicate with any track tagged with another spelling is refused "
                "(`tags_still_differ`, naming up to ten of the spellings found) and stays a "
                "separate item; the artist's other duplicates still merge.",
            ),
            off(
                "The artist's tracks under another spelling merge too: the duplicate's albums and "
                "tracks move under the primary although their tags still spell the artist "
                "differently, and Plex, which groups tracks by that tag, could split them off "
                "again.",
            ),
        ),
        default=(
            "On: Plex groups tracks by the album-artist tag, so a merge of differently "
            "tagged tracks may not last; Library > Artist Names writes the canonical spelling into "
            "the tags and merges the emptied items itself."
        ),
        interactions=(
            "Plex artist items needs Plex integration on and a library and mapping set. The "
            "spelling checked is the one the merge keeps: the artist-name authority's (your "
            "override, then Artist name spelling, Artist name spelling) or, without one, the "
            "one Merge spelling or Merge spelling, several matches chose. The unification "
            "writes no tags for an artist without a decided spelling, so such duplicates "
            "tagged with the other spelling merge only with this setting off or after an "
            "override. The value is bound into the merge preview."
        ),
        when_to_change=(
            "Turn it off to merge duplicates whose tags you do not want to rewrite, accepting that "
            "Plex may split them off again; otherwise unify the tags in Library > Artist Names, "
            "which merges the items too."
        ),
        safety=(
            "Either way a duplicate matched to another online artist (unless the spelling rule for "
            "several matches decided between them), or holding other artists' tracks or tracks "
            "that are not inventory files, is never merged; every merge is previewed, confirmed, "
            "journaled and verified, and no file is written. A merge is not undone by the tool "
            "(Plex restores no merged item); the journal keeps what a manual reversal needs."
        ),
        example=(
            "If a proposed merge includes a track with an older noncanonical album-artist tag, "
            "the default holds the merge until the tags agree."
        ),
    ),
    "plex_artist_merge_agent_match_canonical": SettingDetails(
        decides=(
            "Which spelling the duplicate-artist merge (Plex artists merge preview and "
            "confirmation, Plex artist items, Merge duplicate items, and the merge plans of "
            "Plex artists check) keeps when the artist-name authority has no canonical "
            "spelling for the artist (`identity_needs_decision`) and exactly one of its "
            "duplicate Plex items is matched by the online agent (a `plex://` or `mbid://` "
            "guid), such as the local '5th Dimension' beside the agent-matched 'The 5th "
            "Dimension'. Desktop, CLI, HTTP API and MCP read the same saved setting."
        ),
        options=(
            on(
                "The agent-matched item's title (look-alikes repaired) is the spelling the merge "
                "keeps (`canonical_source` `agent_matched_item`, noted in the plan), provided that "
                "item holds tracks of the artist and every other item's known tracks are the "
                "artist's. That item is the primary, and the others merge into it as the duplicate "
                "rules allow. Never for Various Artists or for spellings research links to two "
                "MusicBrainz artists (`keep_separate`).",
            ),
            off(
                "Such artists are refused as a whole (`identity_needs_decision`) until an "
                "artist-name override names the spelling.",
            ),
        ),
        default=(
            "On: without it most duplicate-artist groups are refused for want of a spelling, "
            "and the agent-matched item carries the Plex name, the spelling Artist name "
            "spelling set to Plex prefers too."
        ),
        interactions=(
            "Covers exactly one agent match; two or more follow Merge spelling, several "
            "matches, which applies whatever this setting says. Plex artist merge still "
            "refuses a duplicate whose tracks are tagged with the other spelling "
            "(`tags_still_differ`), and the unification writes no tags for an artist without "
            "a decided spelling, so such a group merges only with that setting off or after "
            "an override. Plex artist repair locks a title the merge sets. The value is bound "
            "into the merge preview."
        ),
        when_to_change=(
            "Turn it off when you want to decide the spelling of every undecided artist yourself "
            "(an override in Library > Artist Names) before any of its Plex items merge."
        ),
        safety=(
            "An override always wins: the rule runs only without an authority spelling. Every "
            "merge stays previewed, confirmed, journaled and verified, no file is written, and a "
            "merge is not undone by the tool; the journal keeps every merged item for a manual "
            "reversal."
        ),
        example=(
            "If one duplicate Plex item has the confirmed agent match, this option can use that "
            "item's artist spelling in the merge preview."
        ),
    ),
    "plex_various_artists_after_sync": SettingDetails(
        decides=(
            "Whether a Plex sync merges the Various Artists items it left into the library's "
            "Various Artists item at once. When a sync sets the album artist Various Artists "
            "on a new album, Plex can create a new, unmatched 'Various Artists' artist "
            "instead of filing the album under the one it has, so a search for Various "
            "Artists returns several. After every Plex sync (confirmed Plex sync, confirmed "
            "Plex resync and the post-write syncs of Full Auto, Review writes, duplicate "
            "removals and the artist-name unification) whose files carry a Various Artists "
            "album artist, the artist items Plex added since the sync began are read; one "
            "titled Various Artists in any language (Vários artistas, Varios artistas, "
            "Verschiedene Interpreten, Artistes divers, ...) or matched to MusicBrainz's "
            "Various Artists merges into the primary (the agent-matched item titled Various "
            "Artists), journaled and verified as Merging Various Artists in Plex does; the "
            "sync result reports it (`various_artists`)."
        ),
        options=(
            on(
                "A sync's new Various Artists items merge into the primary at once (Plex's "
                "merge; their albums and tracks move, with play counts, ratings and playlist "
                "entries). A failure is reported in the sync result and never undoes the sync.",
            ),
            off(
                "Such items stay until Plex artists various consolidate preview and "
                "confirmation merges them.",
            ),
        ),
        default=(
            "On: otherwise a search for Various Artists in Plex returns several artist items with "
            "different albums, although the compilations belong together under one Various "
            "Artists item."
        ),
        example=(
            "A Plex library holds seven Various Artists items: the agent-matched 'Various "
            "Artists' with the compilations, 'Vários artistas' (matched to MusicBrainz's Various "
            "Artists, which Plex's agent named in Portuguese) and five unmatched 'Various "
            "Artists' items, the newest created when syncs set the album artist on new albums. "
            "`plex.artists.various.consolidate` merges the six into the agent-matched item, "
            "titled Various Artists; with this setting a later sync's new item merges into it at "
            "once."
        ),
        interactions=(
            "Plex artist repair locks the title Various Artists when the consolidation sets "
            "it. An item titled with a Various Artists name but matched by Plex's agent to "
            "another artist is a real act's and is never merged. The duplicate-artist merge "
            "(Plex artist merge) leaves Various Artists to this consolidation. Albums both "
            "items list may then show twice (Plex album duplicates check)."
        ),
        when_to_change=(
            "Turn it off to merge Various Artists items only after reviewing a preview (Plex "
            "artists various consolidate preview)."
        ),
        safety=(
            "Only items Plex added during the sync are merged, never into a new item, and only "
            "Various Artists items; each merge is journaled before Plex's request and verified "
            "(the items are gone, the primary keeps its agent match, every moved track is under "
            "it). A merge is not undone by the tool (the journal keeps the merged items); media "
            "files never change."
        ),
    ),
    "plex_artist_merge_multi_match_spelling": SettingDetails(
        decides=(
            "By default, when Plex's agent matched items as 5th Dimension and The 5th Dimension, "
            "the title agreeing with the MusicBrainz name stored for their tracks wins; with none "
            "agreeing, the group waits for review. The choice applies only when the artist-name "
            "authority has no canonical spelling and two or more of the artist's duplicate Plex "
            "items have agent matches. The item with the chosen spelling is the primary, and the "
            "other agent-matched items the rule decided between merge into it although Plex "
            "matched them to different online artists. Desktop, CLI, HTTP API and MCP read the "
            "same saved setting; the settings update saves it."
        ),
        options=(
            choice(
                "musicbrainz",
                "MusicBrainz spelling (default)",
                "The agent-matched item whose title matches the artist's MusicBrainz name as the "
                "tool already stores it for these tracks (research of the files' recordings; no "
                "live lookup), compared with look-alikes repaired and typography and case folded "
                "('The' still counts), gives the spelling (`canonical_source` `musicbrainz_name`); "
                "of several agreeing spellings, the one equal to the MusicBrainz name. Left for "
                "review: no stored MusicBrainz name (`no_musicbrainz_name`), no agreeing title "
                "(`musicbrainz_agrees_with_none`), or several agreeing and none exactly "
                "(`musicbrainz_ambiguous`).",
            ),
            choice(
                "most_tracks",
                "Spelling of the item with more tracks",
                "The title of the agent-matched item holding the most of the artist's tracks is "
                "kept (`canonical_source` `most_tracks`); items of different spellings that tie "
                "leave the group for review (`most_tracks_tie`).",
            ),
            choice(
                "review",
                "Leave for review",
                "No spelling is chosen: such groups stay refused (`identity_needs_decision`, "
                "`spelling_review_setting`) until an artist-name override names the spelling.",
            ),
        ),
        default=(
            "MusicBrainz spelling: when Plex has matched two or more items of one artist under "
            "different spellings, the group would otherwise stay refused, and the MusicBrainz "
            "name the tool already stores for the files decides between them without a live "
            "lookup."
        ),
        interactions=(
            "Both automatic choices also leave a group for review when its tracks belong to "
            "several MusicBrainz artists (`several_musicbrainz_artists`: they may be two "
            "acts), when the chosen item holds none of the artist's tracks, or when another "
            "item of the group holds another artist's tracks (re-file them first with the "
            "repair). Exactly one agent match is Merge spelling's (Merge spelling); an "
            "override or the authority's own spelling (Artist name spelling, Artist name "
            "spelling) always comes first. Plex artist merge still refuses duplicates tagged "
            "with another spelling, and Plex artist repair locks a title the merge sets. The "
            "value is bound into the merge preview."
        ),
        when_to_change=(
            "Choose Spelling of the item with more tracks when Plex's most-used name should win, "
            "or Leave for review to decide each such artist yourself with an override; the merge "
            "details say why a group waits."
        ),
        safety=(
            "Research that keeps the spellings apart (`keep_separate`) is never overridden and "
            "Various Artists is never merged. Every merge is previewed, confirmed, journaled and "
            "verified by reading Plex again, no file is written, and a merge is not undone by the "
            "tool; the journal keeps every merged item for a manual reversal."
        ),
        example=(
            "When two Plex items both have agent matches, choose MusicBrainz spelling to use "
            "the shared artist ID's name."
        ),
    ),
    "automation_token_file_enabled": SettingDetails(
        decides=(
            "Whether the background server (`beatneat automation api`) writes its "
            "full-access bearer token to a file when it starts, so other programs on this PC can "
            "find and call the running server. Only that process reads the setting, once at start: "
            "a change takes effect the next time the background server starts, and the desktop and "
            "the MCP server publish no token files. The token itself does not depend on it: "
            "`--token`, else `BEATNEAT_API_TOKEN`, else a stable token kept in Windows Credential "
            "Manager."
        ),
        options=(
            on(
                "The token goes to Token file location, in a file created with a protected "
                "access list whose one entry is the signed-in user and read back before it "
                "counts; if that permission cannot be set or verified, nothing is written and "
                "the server says so on stderr but still serves. A connection file "
                "`automation-api.json` (URL, port, process, token file paths, retry window; "
                "no token) is published too, beside the playback token file when one is "
                "issued, else beside this file.",
            ),
            off(
                "No API token file is written; programs need `--token`, "
                "`BEATNEAT_API_TOKEN` or the credential store to call the server. The "
                "playback token file and the connection file are still published while "
                "Playback token is on; with both off there is no connection file.",
            ),
        ),
        default=(
            "On: without a published file the bearer token exists only where the process that "
            "started the server put it; the published file and the stable stored token let local "
            "clients find the server and survive its restarts."
        ),
        interactions=(
            "Token file location is used only while this is on (the desktop disables it "
            "otherwise). Playback token and Playback token location publish the second token "
            "and decide where the connection file goes; Bridge retry window travels in the "
            "connection file. `beatneat automation drain` finds the token through the "
            "connection file."
        ),
        when_to_change=(
            "Turn it off when no program on this PC should read the full-access token from disk, "
            "for example when every client is given `BEATNEAT_API_TOKEN`; keep it on for local "
            "tools such as `automation drain` to find the running server."
        ),
        safety=(
            "The token is never printed or logged (the server names only where it came from and "
            "which files it published), and the server listens on a loopback address only. Turning "
            "the setting off does not delete a file an earlier start published, and with the "
            "stored token that file stays valid: delete it yourself if it should go."
        ),
        example=(
            "Turn this off if your automation client already gets its full-access token from "
            "the system credential store."
        ),
    ),
    "automation_token_file": SettingDetails(
        decides=(
            "Where the background server (`beatneat automation api`) publishes its "
            "full-access token while API token file is on. Only that process reads it, when "
            "it starts, so a change takes effect at its next start. A machine path: settings "
            "profiles do not carry it, and importing one keeps this computer's value."
        ),
        options=(
            level(
                "Empty",
                "The default folder shown in Settings. A new Windows library normally uses "
                r"`%LOCALAPPDATA%\DanTheRealMan\BeatNeat`. An existing one can use "
                r"`%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner`. "
                "The file is `automation-api-token.txt`. Use `null` to restore this default.",
            ),
            level(
                "A file path",
                "An absolute file path: a drive letter, a UNC path or a path starting with /, at "
                "most 1,024 characters and not ending in a separator; anything else is refused. "
                "Its folder is created when missing. The connection file names the path, so "
                "clients that read it find the token anywhere; the connection file itself moves "
                "beside this file only when no playback token is issued.",
            ),
        ),
        default=(
            "Empty: the per-user application folder, where the connection file and the "
            "playback token are published by default and where clients look first."
        ),
        interactions=(
            "Used only while API token file is on. With Playback token off, the connection "
            "file `automation-api.json` is written beside this file instead of beside "
            "Playback token location."
        ),
        when_to_change=(
            "Set a path only when a program expects the token at a fixed place; leave it empty "
            "otherwise."
        ),
        safety=(
            "Wherever it is, the file is written only with an access list that lets the signed-in "
            "user alone read it, or not at all. Changing the location does not delete a file "
            "published at the old one."
        ),
        example=(
            "If you select another file location, a client that relies on the default file "
            "needs the new location."
        ),
    ),
    "automation_playback_token_enabled": SettingDetails(
        decides=(
            "Whether the background server (`beatneat automation api`) issues a second, "
            "playback-only bearer token beside the full-access one and publishes it to its own "
            "user-only file. Only that process reads the setting, at start, so a change takes "
            "effect at its next start. The playback bridge (`beatneat automation mcp --client`, "
            "the installed `beatneat_playback_bridge.py` or BeatNeat's extension in the Claude "
            "app) calls the server with this token."
        ),
        options=(
            on(
                "The token is `BEATNEAT_API_PLAYBACK_TOKEN`, else a stable token kept in "
                "Windows Credential Manager (one for that run only when the store cannot be "
                "used); it must have at least eight characters and differ from the "
                "full-access token, or the server does not start. It is written to Playback "
                "token location and the connection file goes beside it. It may call only "
                "play, Stop, Pause, Continue and playback status, Plex track links, System "
                "status, Activity and the readiness routes; anything else answers 403 "
                "`token_scope_refused`.",
            ),
            off(
                "No playback token is issued or published: the server accepts only the full-access "
                "token, the playback bridge has no token the server accepts, and the connection "
                "file is written beside the API token file (when that is published).",
            ),
        ),
        default=(
            "On: a playback client (a Claude page playing tracks) needs no more than playback, "
            "Plex track links and status, so it should not hold the full-access token."
        ),
        interactions=(
            "Independent of API token file: the playback token file is published even while "
            "that is off. Playback token location is used only while this is on (the desktop "
            "disables it otherwise). Bridge retry window decides how long the bridge waits "
            "for a restarting server."
        ),
        when_to_change=(
            "Turn it off when no playback client uses the running server; keep it on for the "
            "playback bridge a Claude client is registered with."
        ),
        safety=(
            "Every operation the playback token may call changes no media file, database row "
            "or Plex item (Plex track links only reads). The token is never printed or "
            "logged. Turning the setting off does not delete a file an earlier start "
            "published, but the server no longer accepts its token."
        ),
        example=(
            "A playback bridge can start a track with this token. A request to write tags with "
            "the same token is refused."
        ),
    ),
    "automation_playback_token_file": SettingDetails(
        decides=(
            "Where the background server (`beatneat automation api`) publishes the "
            "playback-only token while Playback token is on, and with it the folder of the "
            "connection file `automation-api.json`. Only that process reads it, at start, so "
            "a change takes effect at its next start. A machine path: settings profiles do "
            "not carry it, and importing one keeps this computer's value."
        ),
        options=(
            level(
                "Empty",
                "The default folder shown in Settings. A new Windows library normally uses "
                r"`%LOCALAPPDATA%\DanTheRealMan\BeatNeat`. An existing one can use "
                r"`%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner`. "
                "The file is `automation-api-playback-token.txt`. Use `null` to restore "
                "this default.",
            ),
            level(
                "A file path",
                "An absolute file path (a drive letter, a UNC path or a path starting with /, at "
                "most 1,024 characters, not ending in a separator). The token and the connection "
                "file are written in its folder, created when missing. A bridge that looks in the "
                "default folder then finds no connection file: the installed bridge needs "
                "`--connection-file` (or `--url` and `--token-file`), and `beatneat automation "
                "mcp --client`, which always looks in the default folder, no longer finds the "
                "server.",
            ),
        ),
        default=(
            "Empty: the per-user application folder, where the playback bridge finds the "
            "connection file and the token without being told."
        ),
        interactions=(
            "Used only while Playback token is on; then the connection file follows this "
            "location, whatever Token file location says. The connection file also carries "
            "Bridge retry window."
        ),
        when_to_change=(
            "Leave it empty unless every playback client is started with `--connection-file` or "
            "`--token-file` pointing at your chosen place."
        ),
        safety=(
            "The token file and the connection file are written only with an access list for the "
            "signed-in user alone, or not at all; the connection file holds no token. Changing the "
            "location does not delete the files published at the old one."
        ),
        example=(
            "After moving the playback file, point the installed bridge to the connection file "
            "written beside it."
        ),
    ),
    "automation_client_retry_seconds": SettingDetails(
        decides=(
            "A refused, timed-out or 502-504 call waits 0.5 s, then twice as long up to 5 s, and "
            "fails with 'retried for N s' after the window; 0 reports it at once. A call made "
            "before the connection or token file exists, as while the server restarts or a deploy "
            "replaces it, is retried the same way. The bridge never reads the saved settings: the "
            "background server writes the value into the connection file `automation-api.json` "
            "when it starts and the bridge reads it there, so a change takes effect at the "
            "server's next start. A bridge started with `--retry-seconds` uses that instead; "
            "without a connection file it waits 45 s."
        ),
        options=(
            level(
                "0",
                "No retry: a call that fails is reported at once, with the reason.",
            ),
            level(
                "1-600",
                "Seconds a call keeps retrying, waiting 0.5 s and then twice as long each time (at "
                "most 5 s) and re-reading the connection file each time (the port may change); "
                "after the window the call fails with the last reason ('retried for N s'). Other "
                "answers (403, any other 4xx, 500) are reported at once, and a 401 re-reads the "
                "token file once.",
            ),
        ),
        default=(
            "45 s, so a playback call made while the server restarts or a deploy replaces "
            "it waits for the server instead of failing."
        ),
        interactions=(
            "Published only while the server writes a connection file, that is while API "
            "token file or Playback token is on and its file could be written. Independent of "
            "Busy-server retry window, which governs Plex reads."
        ),
        when_to_change=(
            "Raise it when restarts or deploys take longer and playback calls fail with 'retried "
            "for 45 s'; lower it, or set 0, when a client should hear at once that the server is "
            "down."
        ),
        safety=(
            "Only the bridge's waiting changes: the bridge never opens the database and calls only "
            "what the playback token allows, so a retried call changes no media file, database row "
            "or Plex item."
        ),
        example=(
            "A 45-second retry window lets a playback request wait through a short server restart."
        ),
    ),
    "desktop_takeover_idle_seconds": SettingDetails(
        decides=(
            "The default 120 s outlasts the pauses between a client batch's approve, Full Auto "
            "and verify steps, and after 30 minutes without such quiet the window gives up and "
            "stays read-only. The window reads the server's status (`GET /v1/status/busy`) every "
            "5 s and asks for the drain only once no operation is in flight and the last one "
            "finished (reads included) at least this long ago, so a client's batch, which runs as "
            "separate operations, is not cut between two of them. Drain now in the confirmation "
            "or the progress dialog asks at once instead. The value is read when the take-over "
            "starts."
        ),
        options=(
            level(
                "10-119",
                "Shorter than the default: a pause that long already counts as idle, so the drain "
                "can come between two operations of a client batch that pauses longer.",
            ),
            level(
                "120-900",
                "The default up to 15 minutes: the drain waits for a longer quiet period. The "
                "wait still gives up after 30 minutes (a fixed cap) with nothing asked and the "
                "window read-only ('did not stay idle'); Take over writing… can then be asked "
                "again, or Drain now chosen.",
            ),
        ),
        default=(
            "120 s: longer than the pause an automation client leaves between the operations of "
            "one batch (approve, Full Auto, verify), shorter than the gap between batches."
        ),
        interactions=(
            "Applies only to Wait until idle; the exit wait that follows the drain is "
            "Take-over exit wait. Only a background server on this computer holding the "
            "database writer lease is ever asked. Machine-local: it times this computer's "
            "server, so settings profiles neither export nor import it."
        ),
        when_to_change=(
            "Raise it when the clients of the server pause longer between the operations of one "
            "batch; lower it when the server is used interactively and short pauses are real "
            "ends of work."
        ),
        safety=(
            "Only when the drain is asked for changes: waiting reads the server's status and asks "
            "nothing of it, and the drain itself still lets every write in flight finish."
        ),
        example=(
            "The last request finished a minute ago. With a two-minute idle wait, the desktop "
            "waits another minute if no request arrives."
        ),
    ),
    "restart_drained_server_on_close": SettingDetails(
        decides=(
            "By default automation, operation runs, scheduled update checks and the server's Plex "
            "work go on after the window closes; Leave it stopped keeps all background work off "
            "until the server is started again. The server publishes how it was started in its "
            "connection file (automation-api.json, readable only by your Windows account): the "
            "program and its arguments, its folder and the log its output goes to. On close the "
            "window starts exactly that again, detached so that it outlives the window, with the "
            "same API token in its environment (never on its command line), its output appended "
            "to the same log. The new server starts read-only and takes the database writer "
            "lease, with its own startup recovery, within about 20 seconds of the window "
            "releasing it."
        ),
        options=(
            choice(
                "restart",
                "Start the server again",
                "The default. Closing the window starts the server it drained, so automation, "
                "operation runs, scheduled update checks and the server's Plex work go on. A "
                "start that fails (its program or folder is gone, or it exits at once, for "
                "example because its port is taken) is shown as a banner the next time the "
                "desktop starts. A server that did not publish how it was started (an older "
                "version) cannot be started again: the closing window says how to start it.",
            ),
            choice(
                "leave",
                "Leave it stopped",
                "Closing the window leaves the server stopped: nothing writes "
                "in the background until you start it again (beatneat automation api).",
            ),
        ),
        default=(
            "Start the server again: Take over writing is meant to borrow the writer lease for "
            "a while, not to switch the background work off."
        ),
        interactions=(
            "Only a server this window drained is started, only when it has exited (a server "
            "whose drain was cancelled with Let the server continue, or which still drains, "
            "keeps running and is not started twice), and never while another process holds "
            "the database writer lease. Take-over idle time and Take-over exit wait "
            "(Take-over idle time, Take-over exit wait) time the drain itself. Machine-local: "
            "it starts a program on this computer, so settings profiles neither export nor "
            "import it."
        ),
        when_to_change=(
            "Choose Leave it stopped when you start the server yourself (a scheduled task, a "
            "service manager or a deploy script) and the window must not start a second one."
        ),
        safety=(
            "The window starts only the command the server itself published, from its own "
            "folder, never through a shell; the token travels in the environment and is never "
            "shown or written. Closing never waits for the server, never ends a drain and never "
            "changes a file or the database; the restarted server recovers before it writes."
        ),
        example=(
            "After taking over writing for a maintenance job, close the desktop to let the "
            "server start again and take back the writer lease."
        ),
    ),
    "server_job_on_window_close": SettingDetails(
        decides=(
            "What closing the window does to a long job this window started or continued on "
            "the background server (while the server holds the database writer): a fingerprint "
            "or identification run from a track's menu, a Full Auto run, a removal, a Plex sync, "
            "a tool's run, or a run you continued from Home. It is read when the window closes. "
            "Jobs that run in the window itself (a scan, fingerprinting or identification while "
            "this window writes, a conversion, a comparison of duplicates) "
            "always pause on close and keep their progress on disk, whatever this says: they "
            "can't go on once the window is gone."
        ),
        options=(
            choice(
                "keep_running",
                "Keep it running on the server",
                "The default for now. Closing the window leaves the job running on the server: "
                "it finishes there, and Home and Activity show its result the next time you "
                "open BeatNeat.",
            ),
            choice(
                "pause",
                "Pause it",
                "Closing the window asks the server to pause the job at its next safe point. "
                "What is done stays done, its progress is kept, and the server lets go of the "
                "job's workers. Continue picks it up from Home's Running and next, the activity "
                "strip or the job's own Start, which offers Continue from where it paused or "
                "Start over.",
            ),
        ),
        default=(
            "Keep it running on the server: a server job is meant to go on without the "
            "window. This default is provisional and may change."
        ),
        interactions=(
            "Only jobs this window started or continued are paused: a job another program or "
            "another window started on the server keeps running either way. A job that can't "
            "hold part-way (one step that runs to its end) keeps running either way. Pausing "
            "never asks for a new confirmation; a job that writes files needs one again only "
            "when it continues. After a take-over, on close decides whether a server this "
            "window drained starts again."
        ),
        when_to_change=(
            "Choose Pause it when you close the window to stop all work for a while (to free "
            "the computer, or before you unplug a drive), and want to pick each job up later "
            "where it paused."
        ),
        safety=(
            "Pausing waits for the job's safe point: the file being written is finished, and "
            "nothing already done is undone. Closing the window never waits more than a few "
            "seconds for the server's answer; if the server does not answer, the job keeps "
            "running there."
        ),
        example=(
            "You start identifying 2,000 tracks from Library's track menu while the background "
            "server writes, and close the window after 600. With Pause it the job pauses at 600 "
            "of 2,000; the next day Home offers Continue, and it goes on from track 601."
        ),
    ),
    "desktop_takeover_wait_minutes": SettingDetails(
        decides=(
            "How long a read-only window's Take over writing… waits, after asking the background "
            "server to drain and exit, for that server's process to end. When it has, the "
            "window takes the database writer lease (startup recovery first). When it has not "
            "by then, the window stays read-only and says so: the server keeps draining (new "
            "writes refused) and exits when its running batch has finished, and the notice offers "
            "Let the server continue (cancel the drain). The value is read when the take-over "
            "starts; the confirmation names it."
        ),
        options=(
            level(
                "1-59",
                "Shorter than the default: the window stops waiting sooner and says the server is "
                "still draining; a long batch in flight usually outlasts it.",
            ),
            level(
                "60-1440",
                "The default (an hour) up to 24 hours: the window waits that long for the exit. "
                "Stop waiting for the server ends the wait at any time; the server keeps draining "
                "either way.",
            ),
        ),
        default=(
            "60 minutes, the default wait of `beatneat automation drain`: long enough "
            "for most batches in flight to finish."
        ),
        interactions=(
            "Starts after the idle wait (Take-over idle time, Take-over idle time) or at once "
            "with Drain now. A read-only window cannot save settings: change it through the "
            "running server (changing Settings) or in a window that holds the lease; a window "
            "uses the value it loaded at its start. Machine-local: settings profiles neither "
            "export nor import it."
        ),
        when_to_change=(
            "Raise it when the server's batches take longer than an hour; lower it when you would "
            "rather hear sooner that the server is still busy (and cancel its drain)."
        ),
        safety=(
            "Only how long the window waits changes: the drain never interrupts a write in "
            "flight, the window never takes the lease while the server still holds it, and it "
            "never cancels the drain on its own."
        ),
        example=(
            "Set this to 15 minutes if you want the desktop to stop waiting after a quarter "
            "hour and stay read-only."
        ),
    ),
}
