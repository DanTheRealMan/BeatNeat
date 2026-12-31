"""What each tool finds in the trial's demo library, asked of BeatNeat itself without a window.

Started by ``tests/integration/test_trial_copy.py`` behind the trial's walls, never by hand. The
answers go to ``logs/findings.json``. Only checks and previews run here.
"""

from __future__ import annotations

import contextlib
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from scripts.trial import answers, isolation, lock, servers, window


def look(service: Any, music: Path) -> dict[str, Any]:
    def ask(operation: str, **arguments: Any) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    def names(rows: Any, field: str = "path") -> list[str]:
        return sorted(Path(str(row[field])).name for row in rows)

    def wrong(operation: str) -> list[str]:
        return names(row for row in ask(operation)["items"] if row.get("status") != "ok")

    songs = [str(p) for p in sorted(music.rglob("*")) if p.suffix in servers.SOUNDS]
    beam = str(next((music / "Quiet Lighthouse" / "Beam").glob("*.flac")))
    compared = ask("plex.compare", paths=songs)["items"]
    artists = ask("library.artist_names.audit")["items"]
    checkup = ask("library.checkup.run")
    return {
        "songs": len(songs),
        "plex_sync": names((r for r in compared if r["status"] != "synchronized"), "source_path"),
        "plex_other_covers": names((r for r in compared if r.get("album_cover")), "source_path"),
        "plex_artists": ask("plex.artists.audit"),
        "album_duplicates": ask("plex.album_duplicates.audit"),
        "plex_playlist_repeats": ask("plex.playlists.repeats.audit"),
        "plex_playlists": ask("plex.playlists.snapshot"),
        "plex_sidecars": ask("plex.nfo.preview", path=beam, kind="album"),
        "kodi_library": ask("media_servers.kodi.clean.preview"),
        "kodi_playlists": ask("media_servers.kodi.playlists.repair.preview", device="Living room"),
        "kodi_album_covers": ask("media_servers.kodi.album_covers.check", device="Living room"),
        "jriver_playlists": ask("media_servers.jriver.playlists.repair.preview"),
        "artist_names": [(row["name"], row["classes"]) for row in artists if row["classes"]],
        "release_ids": wrong("library.release_ids.audit"),
        "credits": wrong("library.credits.audit"),
        "comment_frames": wrong("library.comment_frames.audit"),
        "content_mismatch": wrong("library.content_mismatch.audit"),
        "rolled_back_approvals": ask("review.rolled_back_approvals.preview"),
        "genres": ask("library.genres.repair.plan"),
        "missing_albums": ask("library.missing_albums.report", artist="Marlow Finchley"),
        "musicbrainz_recheck": ask("library.musicbrainz_recheck.status"),
        "folder_art": ask("library.folder_art.audit"),
        "cover_facts": ask("library.cover_facts.status"),
        "decode_verify": ask("library.decode_verify.audit")["damaged_paths"],
        "checkup": checkup,
        "review": len(ask("review.queue.list")["items"]),
    }


def main() -> int:
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    data = isolation.active().data
    answers.install(servers.folder_of(data))
    log = (data / "logs" / "findings.txt").open("w", encoding="utf-8", buffering=1)
    with log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            with lock.held(data), window.made_up_servers(data) as ports:
                window.connect_settings(data, ports)
                service = AutomationService.open(AppPaths.from_platform())
                try:
                    found = look(service, data / "home" / "Music")
                finally:
                    service.close()
            text = json.dumps(found, default=str, ensure_ascii=False, indent=1)
            (data / "logs" / "findings.json").write_text(text, encoding="utf-8")
        except Exception:
            traceback.print_exc()
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
