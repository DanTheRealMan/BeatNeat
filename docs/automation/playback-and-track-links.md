# Playback and track links

**[Automation](../automation.md)** · Previous: [Plex](plex.md) · Next: [Maintenance, settings and updates](maintenance-settings-and-updates.md)

<a id="play-a-track-on-this-pc-and-link-to-plex-0747"></a>
## Play a track and link to Plex

A playlist-curation page hosted on claude.ai (an artifact) cannot reach this PC: the page may not
load local files and the browser refuses its requests to a localhost server, so a Play button that
calls a "music-preview helper" on `localhost` fails with *the helper isn't reachable here*. There
are two ways around it, both through the shared service (API, MCP, CLI):

1. **`library.play`** plays one library track on this PC, called by Claude (or any MCP/API/CLI
   client), or by the page itself through the Claude desktop app's host bridge to the
   [playback-only MCP server](#playback-only-mcp-server).
2. **`plex.track.links`** returns links that open a track in Plex, which a page shows as ordinary
   links.

Neither changes a media file, a database row or a Plex item; Plex is only read with `GET`.

### `library.play`

Give exactly one of `track_id`, `path` or `rating_key`. If you save a playlist for later,
keep each song's BeatNeat ID. It stays with the song when BeatNeat renames the file.

| Argument | Meaning |
|---|---|
| `track_id` | BeatNeat's positive integer `inventory_record_id` for this song in this library. |
| `path` | An absolute path inside the library roots. By default this plays the file at that path now, even if a different song used to have that name. |
| `follow_renames` | Optional with `path` only. The default is `false`. Set it to `true` to follow a recorded rename in the same call. |
| `rating_key` | A Plex track's rating key. BeatNeat reads the item (`GET /library/metadata/<key>`), maps its file path back through the saved Windows-to-Plex mapping (QNAP volume aliases included) and prefers the inventoried spelling. |
| `start_seconds` | Optional, 0-86,400: where playback starts. |
| `preview_seconds` | Optional, 1-600: play only this long. Without `start_seconds` a preview starts about one third into the track (earlier when the track is too short for the whole preview). |
| `player` | `builtin` (default; the playback-only server defaults to `default_app`) or `default_app`. |

**After Rename.** If the old file is missing and BeatNeat can verify exactly one song
and its current file, the default call reports the current path without playing anything.
With `follow_renames: true`, the same request plays the verified file and returns
`renamed: true`, `played_path` and `track_id`. If several songs used the path or another
song now occupies it, the request to follow it fails. Use the intended song's `track_id`.
After Undo restores the original file to its old name, that path works again.

Both the old and current paths must be inside the library roots (the saved scan roots
plus the Plex Windows root when Plex is on). Only a regular file with a supported audio
extension can play. BeatNeat refuses relative paths, `.`/`..` components, symbolic links
and files reached through a linked folder or junction below the root.

**Built-in player.** One engine per process (`audio/playback.py`, `PlaybackEngine`) plays one track
at a time: a new `library.play` stops the current track first. It is Qt Multimedia (`QMediaPlayer` +
`QAudioOutput`): PySide6 is already a dependency and ships Qt's FFmpeg media backend, and the engine
runs headless, so the API and MCP servers play without a window (the engine's worker thread creates
the Qt core application when the process has none, and the desktop uses the same engine for Play).
BeatNeat sends MP3, M4A/MP4, FLAC, Ogg Vorbis, WMA and MP2 directly to Qt for playback.

Qt's FFmpeg build has no Monkey's Audio decoder, so an APE file is first decoded by the external
`ffmpeg` (setting `ffmpeg_executable`, the one lossless conversion uses) into a temporary 16-bit WAV
in `<cache>/temp/playback/<pid>-<id>/`, never next to the media; the WAV is deleted when the track
stops, finishes or is replaced, the folder when the process exits, and leftovers of a crashed
process after six hours. A decoded track covers the preview window, or at most the first 15 minutes
(`decoded_until_seconds` says where it ends). `ffplay` was considered: it plays every format ffmpeg
decodes but is missing from some ffmpeg builds, cannot pause and reports no position. Limits:
playback goes to Windows' default output device at full stream volume (the system mixer controls
loudness); positions are reported by Qt and may lag by a fraction of a second after a seek (WMA
most); the player stops when its process exits, so a CLI `automation call library.play` with the
built-in player keeps running until the track or preview ends (Ctrl+C stops it), and
`library.play.stop` / `.status` refer to the calling process's player (the API or MCP server's own
when called there).

**Registered player.** `player=default_app` hands the validated file to the Windows registered
player (`os.startfile`) and returns `state` `opened`; `start_seconds` and `preview_seconds` do not
apply (they are listed in `ignored`), and a playing built-in track is stopped first so only one
track plays.

**Result and status.** The built-in player returns its status once the track plays (or refuses
with the reason: a load error, a missing ffmpeg for APE, no audio device). `library.play.status`
(read-only) reports `state` (`idle`, `loading`, `playing`, `paused`, `stopped`, `finished`,
`error`), `path`, `rating_key`, `title`, `artist`, `album`, `position_seconds`,
`duration_seconds`, `start_seconds`, `preview_seconds`, `ends_at_seconds`, `decoded_with_ffmpeg`,
`decoded_until_seconds`, `started_at`, `message`, `backend` (`qt_multimedia`), `default_player`
and `last_external_open` (the last file handed to the registered player). `library.play.stop`,
`.pause` and `.resume` control the built-in player; pausing or resuming when nothing plays is
refused (HTTP 409).

| Interface | Play | Stop / pause / resume | Status |
|---|---|---|---|
| HTTP | `POST /v1/library/play` (400 when refused, 422 for a malformed body) | `POST /v1/library/play/stop`, `/pause`, `/resume` | `GET /v1/library/play/status` |
| MCP | `library_play` | `library_play_stop`, `library_play_pause`, `library_play_resume` | `library_play_status` |
| CLI | `automation call library.play` | `automation call library.play.stop` (etc.) | `automation call library.play.status` |

For example, while the original path still names the right song, use
[`library.paths.resolve`](reference/library-and-inventory-operations.md#op-library-paths-resolve)
on the full service to get its `inventory_record_id`. If it returns `42`, use that ID
for a preview even after Rename. A caller holding only the old path can opt in to following it.

```bash
uv run beatneat automation call library.paths.resolve --input '{"paths": ["D:\\Music\\Album\\Song.mp3"]}'
uv run beatneat automation call library.play --input '{"track_id": 42, "preview_seconds": 30}'
uv run beatneat automation call library.play --input '{"path": "D:\\Music\\Album\\Song.mp3", "follow_renames": true}'
uv run beatneat automation call library.play --input '{"rating_key": "275862", "player": "default_app"}'
```

### `plex.track.links`

Takes `paths` and/or `rating_keys` (1-500 together). A path is mapped to its Plex path and found
with the exact `file=` lookup (no catalog paging; a folded spelling is accepted only when it is not
another local file); a rating key is read with `GET /library/metadata/<keys>`. Each resolved item
gives `rating_key`, `title`, `artist`, `album`, `album_artist`, `path` and:

| Field | Value |
|---|---|
| `plex_web_url` | **Primary.** This server's own Plex Web: `http://<server>:32400/web/index.html#!/server/<machineIdentifier>/details?key=%2Flibrary%2Fmetadata%2F<ratingKey>`, with the server URL from Settings and the `machineIdentifier` Plex reports at `/`. |
| `app_plex_url` | Secondary: `https://app.plex.tv/desktop/#!/server/<machineIdentifier>/details?key=%2Flibrary%2Fmetadata%2F<ratingKey>`, the form python-plexapi's `getWebURL` builds (Tautulli's links use the same route). Plex does not document its web app's routes. app.plex.tv must be signed in to an account of this server and must be able to connect to it (Remote Access, or a plex.direct address the LAN's DNS resolves); when it cannot, it shows the item as unavailable, which is what a listener sees, so pages should link `plex_web_url` first. |
| `plexamp_url` | Always `null`: Plexamp's `plexamp://` scheme (since 4.12.1) only opens the app; Plex documents no way to open or play a track with it, and no link is invented. |

`unresolved` lists every input that gave no link, with its `index`, `input`, `input_kind` and
`reason` (not a rating key, no such track, outside the Windows-to-Plex mapping, not absolute,
`..`, not in Plex yet). `server` gives the server name, machine identifier and `web_base_url`;
`notes` repeats the rules below. **No link ever contains the Plex token**: the token is sent only
in the request header to the configured server, and the links are built from the server URL,
the machine identifier and the rating key alone.

**How a page uses the links.** Render plain anchors that open a new tab:
`<a href="{plex_web_url}" target="_blank" rel="noopener">Open in Plex</a>`. Do not embed: Plex Web
refuses to be framed, and an `<audio src>` pointing at the server would need the token in the URL
(any viewer of the page could read it) and, from an `https` page such as claude.ai, is blocked as
mixed content because the LAN server speaks plain `http`. So no streaming URL is offered.

| Interface | Links |
|---|---|
| HTTP | `POST /v1/plex/track-links` (400 for 0 or more than 500 inputs or when Plex is not configured) |
| MCP | `plex_track_links` |
| CLI | `automation call plex.track.links --input '{"rating_keys": ["275862"], "paths": ["D:\\Music\\a.mp3"]}'` |

### For page builders

* A claude.ai artifact cannot reach `localhost` or local files. Do not build a Play button that
  fetches `http://127.0.0.1:...`; it fails on every viewer.
* For "open in Plex", call `plex.track.links` (Claude does this while building or refreshing the
  page) and render the `plex_web_url` of each track as a plain link (`target="_blank"`); offer
  `app_plex_url` only as a secondary link.
* For "play here", ask Claude to call `library.play` with a `track_id`, `path` or `rating_key`.
  In the Claude desktop app, a page can call
  [BeatNeat's extension](servers-clients-and-runs.md#the-extension-for-the-claude-app) as
  `host:BeatNeat` or use the playback-only MCP server below.

### Playback-only MCP server

`beatneat automation mcp --playback-only` is safe to run beside the sole-writer API server:

* it offers exactly four tools, `library_play`, `library_play_stop`, `library_play_status` and
  `plex_track_links` (same arguments as above), and refuses every other tool and operation;
* it never constructs the database writer lease, never upgrades the schema, never runs startup
  recovery and does not import the automation service (it starts in about a second);
* it opens the inventory database lazily and read-only (SQLite `mode=ro` plus
  `PRAGMA query_only=ON`). With `--library-root`, a plain path to an existing file needs
  no database. An ID, a missing old path or a request to follow renames needs the inventory.
* `library_play` defaults to the registered Windows player (`default_app`); `--player builtin`
  makes the in-process player the default (a call may still pass `player`);
* path validation is the same: a supported audio extension, a regular file, inside the saved
  library roots (for example `D:\Music`, the Plex Windows root), no links; `--library-root
  <folder>` (repeatable) replaces the saved roots.

Register it once as a user-scope MCP server (use the absolute path of the installed
`beatneat.exe`, or `uv run` in a checkout):

```powershell
claude mcp add --scope user beatneat-playback -- "C:\path\to\beatneat\.venv\Scripts\beatneat.exe" automation mcp --playback-only
```

For the Claude desktop app, add the same command to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "beatneat-playback": {
      "command": "C:\\path\\to\\beatneat\\.venv\\Scripts\\beatneat.exe",
      "args": ["automation", "mcp", "--playback-only"]
    }
  }
}
```

A page opened in the Claude desktop app reaches it as the host server `host:beatneat-playback`
(declare the `mcp` capability with that server and the tools it calls):

```js
const mcp = await claude.use("mcp");            // null outside the desktop app: hide Play
const result = await mcp.callTool("host:beatneat-playback", "library_play", {
  track_id: track.inventory_record_id,           // saved when the page was built
  player: "builtin",
  preview_seconds: 30,
});
// result.payload: {"player": "builtin", "state": "playing", "title": ..., ...}
```

Outside the desktop app (a browser tab) the call fails with `server_not_connected`, so a page
keeps a fallback (the Plex link). The app may ask the viewer to confirm `library_play`, because it
is not annotated read-only (it starts a player); `library_play_status` and `plex_track_links` are
read-only. A running instance holds the virtual environment's `beatneat.exe` open like every
other BeatNeat process, so stop it (quit the Claude app or remove the server) before deploying a
new build into that environment.

**[Automation](../automation.md)** · Previous: [Plex](plex.md) · Next: [Maintenance, settings and updates](maintenance-settings-and-updates.md)
