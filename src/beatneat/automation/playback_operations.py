"""``library.play`` and ``plex.track.links`` for every automation interface (0.7.47).

A playlist-curation page hosted on claude.ai cannot reach this PC: it may not load local files
or call a localhost server. Two things are offered instead:

* ``library.play`` plays one library track on this PC, either in the process's built-in player
  (:mod:`beatneat.audio.playback`) or by handing the file to the Windows registered player
  (``player=default_app``, ``os.startfile``). The path (or the Plex rating key, resolved through
  the saved Windows-to-Plex mapping and the inventory) must be a current regular supported audio
  file inside the saved library roots; symbolic links and linked folders are refused.
  ``library.play.stop`` / ``.pause`` / ``.resume`` / ``.status`` control the built-in player.
* ``plex.track.links`` turns library paths or rating keys into links that open the track in Plex:
  the LAN server's own Plex Web (``plex_web_url``, the primary link) and Plex's hosted app
  (``app_plex_url``). Plexamp has no documented track deep link, so ``plexamp_url`` is ``null``.
  No link ever carries the Plex token.

None of these operations changes media, the database or Plex; Plex is only read with ``GET``.
The same class serves the full automation service and the read-only playback MCP server
(:mod:`beatneat.automation.playback_server`), which differ only in the :class:`PlaybackHost`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexLocalFileProbe,
    PlexPathMapper,
    PlexTrack,
    normalize_plex_path,
    plex_track_is_same_file,
)
from beatneat.audio.media import is_supported_media_path
from beatneat.audio.playback import (
    PlaybackEngine,
    PlaybackError,
    PlaybackRequest,
    audio_file_problem,
    validate_window,
)
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.playback_identity import PlaybackIdentity, owners_of_name, playback_identity
from beatneat.db.repositories import RootRepository, normalize_path

MAX_LINK_ITEMS: Final = 500
PRIMARY_LINK: Final = "plex_web_url"
_RATING_KEY = re.compile(r"[0-9]{1,12}")
type PlayerChoice = Literal["builtin", "default_app"]
PLAYERS: Final[tuple[PlayerChoice, ...]] = ("builtin", "default_app")

LINK_NOTES: Final[dict[str, str]] = {
    "plex_web_url": (
        "Primary link. Plex Web served by this Plex Media Server on the LAN "
        "(http://<server>:32400/web); opens the track's page when the browser is on the same "
        "network and signed in to Plex (or the network is allowed without sign-in)."
    ),
    "app_plex_url": (
        "Secondary. The same route through Plex's hosted app (python-plexapi's getWebURL form). "
        "It opens only when app.plex.tv is signed in to an account of this server and can "
        "connect to it (Remote Access, or a reachable plex.direct address on the LAN); on a "
        "network that blocks that connection it reports the item as unavailable."
    ),
    "plexamp_url": (
        "Always null: Plexamp's plexamp:// scheme only opens the app (Plex, 4.12.1) and has no "
        "documented way to open or play a track."
    ),
    "embedding": (
        "Use plain links (<a href target=_blank rel=noopener>). Plex pages refuse to be framed, "
        "and an <audio> element pointing at the server would need the Plex token in its URL "
        "(and, from an https page, is blocked as mixed content), so neither is offered."
    ),
}


@dataclass(frozen=True, slots=True)
class InventoryTrack:
    """The few inventory columns playback reports (read with an explicit column list)."""

    path: Path
    title: str | None
    artist: str | None
    album: str | None
    duration_seconds: float | None


def _startfile(path: str) -> None:
    starter = getattr(os, "startfile", None)
    if starter is None:  # pragma: no cover - Windows is the supported platform
        raise PlaybackError("Opening the registered player needs Windows (os.startfile).")
    starter(path)


@dataclass(frozen=True, slots=True)
class PlaybackHost:
    """What playback needs from its process: the database, settings, Plex and the engine."""

    session_factory: Callable[[], Session]
    settings: Callable[[], UserSettings]
    plex: Callable[[], tuple[UserSettings, PlexClient, PlexPathMapper]]
    engine: Callable[[], PlaybackEngine]
    default_player: PlayerChoice = "builtin"
    # The playback server's --library-root: these roots replace the saved ones (no database read
    # for a path-only play).
    library_roots: tuple[Path, ...] | None = None
    # None: os.startfile (the Windows registered player).
    opener: Callable[[str], None] | None = None


def validate_library_file(raw: str | os.PathLike[str], *, roots: Sequence[Path]) -> Path:
    """A current regular supported audio file inside ``roots``, as an absolute path.

    Refuses relative paths, ``.``/``..`` components, paths outside every root, unsupported
    extensions, missing files, symbolic links and files reached through a linked folder
    (symbolic link or junction) below the root.
    """

    candidate = _library_candidate(raw, roots)
    problem = audio_file_problem(candidate)
    if problem is not None:
        raise PlaybackError(problem)
    return candidate


def _library_candidate(raw: str | os.PathLike[str], roots: Sequence[Path]) -> Path:
    """Check the requested location even if the file has moved since the request."""
    text = os.fspath(raw).strip()
    if not text or "\x00" in text or len(text) > 32_767:
        raise PlaybackError("A library file path is required.")
    candidate = Path(text)
    if not candidate.is_absolute():
        raise PlaybackError("The path must be an absolute library path.")
    if any(part in {".", ".."} for part in candidate.parts):
        raise PlaybackError("The path must not contain '.' or '..' components.")
    containing = [root for root in roots if candidate.is_relative_to(root) and candidate != root]
    if not containing:
        raise PlaybackError(
            "The file is outside the saved library roots; only library files can be played."
        )
    root = max(containing, key=lambda item: len(item.parts))
    current = root
    for part in candidate.parts[len(root.parts) : -1]:
        current = current / part
        if os.path.islink(current) or _is_junction(current):
            raise PlaybackError("The file is reached through a linked folder; it is not played.")
    return candidate


def _is_junction(path: Path) -> bool:
    checker = getattr(os.path, "isjunction", None)
    return bool(checker(path)) if checker is not None else False


def _check_selectors(track_id: object, follow_renames: object) -> None:
    if track_id is not None and (
        isinstance(track_id, bool) or not isinstance(track_id, int) or not 0 < track_id < 2**63
    ):
        raise PlaybackError("track_id must be a positive whole library song number.")
    if not isinstance(follow_renames, bool):
        raise PlaybackError("follow_renames must be true or false.")


def _missing(path: Path) -> bool:
    """Only definite absence permits a redirect. A broken link still occupies a name."""
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError as exc:
        raise PlaybackError(
            "The selected file is no longer available. Rescan the library."
        ) from exc
    return False


def _verify_song(song: PlaybackIdentity, roots: Sequence[Path]) -> None:
    file = validate_library_file(song.path, roots=roots)
    try:
        stat = file.lstat()
    except OSError as exc:
        raise PlaybackError("The song is no longer available. Rescan the library.") from exc
    if file != song.path or (stat.st_size, stat.st_mtime_ns) != (song.size, song.modified_ns):
        raise PlaybackError("The song has changed since it was recorded. Rescan the library.")


def plex_track_link_urls(
    server_url: str, machine_identifier: str, rating_key: str
) -> dict[str, str | None]:
    """The track's Plex Web links; nothing secret is ever part of them."""

    if _RATING_KEY.fullmatch(rating_key) is None:
        raise ValueError("A Plex rating key is a number.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", machine_identifier):
        raise ValueError("The Plex machine identifier is invalid.")
    route = (
        f"#!/server/{machine_identifier}/details?key="
        f"{quote(f'/library/metadata/{rating_key}', safe='')}"
    )
    return {
        "plex_web_url": f"{server_url.rstrip('/')}/web/index.html{route}",
        "app_plex_url": f"https://app.plex.tv/desktop/{route}",
        "plexamp_url": None,
    }


def configured_plex(
    settings: UserSettings,
    *,
    resolve_token: Callable[[str], str | None] | None = None,
) -> tuple[UserSettings, PlexClient, PlexPathMapper]:
    """The saved Plex client and mapping (as ``AutomationService._configured_plex``)."""

    if not settings.plex_enabled:
        raise ValueError("Enable Plex integration in Settings first.")
    if not settings.plex_library_key:
        raise ValueError("Discover and select a Plex music library first.")
    if not settings.plex_windows_root or not settings.plex_server_root:
        raise ValueError("Configure the Windows-to-Plex music root mapping first.")
    mapper = PlexPathMapper(settings.plex_windows_root, settings.plex_server_root)
    token: str | None = None
    if settings.plex_credential_ref:
        if resolve_token is None:
            from beatneat.providers.credentials import (
                CredentialResolutionError,
                SecureCredentialResolver,
            )

            try:
                token = SecureCredentialResolver().resolve(settings.plex_credential_ref)
            except CredentialResolutionError as exc:
                raise ValueError("Plex credential storage is unavailable.") from exc
        else:
            token = resolve_token(settings.plex_credential_ref)
    if not token:
        raise ValueError("Store a valid Plex token securely and test the connection first.")
    return settings, PlexClient(settings.plex_server_url, token=token), mapper


class PlaybackOperations:
    """The playback and Plex-link operations; the services keep thin delegates."""

    def __init__(self, host: PlaybackHost) -> None:
        self._host = host

    def engine(self) -> PlaybackEngine:
        return self._host.engine()

    # ------------------------------------------------------------------ library.play

    def play(
        self,
        *,
        path: str | os.PathLike[str] | None = None,
        rating_key: str | None = None,
        start_seconds: float | None = None,
        preview_seconds: float | None = None,
        player: str | None = None,
        track_id: int | None = None,
        follow_renames: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Check a file, then play it. ``cancelled`` (0.9.10) is asked once more when the check is
        over: a Stop meanwhile leaves the player as it is, and the answer is its status."""

        _check_selectors(track_id, follow_renames)
        if sum(value is not None for value in (path, rating_key, track_id)) != 1:
            raise PlaybackError("Give exactly one of path, rating_key or track_id.")
        if follow_renames and path is None:
            raise PlaybackError("Use follow_renames only with a path.")
        chosen = player or self._host.default_player
        if chosen not in PLAYERS:
            raise PlaybackError("player must be 'builtin' or 'default_app'.")
        validate_window(start_seconds, preview_seconds)
        plex_track: PlexTrack | None = None
        roots = self._roots()
        song: PlaybackIdentity | None = None
        candidate: Path | None = None
        renamed = False
        if rating_key is not None:
            local, plex_track = self._resolve_rating_key(rating_key)
            file = validate_library_file(local, roots=roots)
        elif path is not None:
            candidate = _library_candidate(path, roots)
            missing = is_supported_media_path(candidate) and _missing(candidate)
            if not missing:
                problem = audio_file_problem(candidate)
                if problem:
                    raise PlaybackError(problem)
            if missing or follow_renames:
                song = self._song_for_name(candidate, missing=missing)
                _verify_song(song, roots)
                renamed = normalize_path(candidate) != normalize_path(song.path)
                if renamed and not follow_renames:
                    raise PlaybackError(
                        f"This song was renamed. Its current path is {song.path} "
                        f"(track_id {song.track_id}). No playback started."
                    )
            file = song.path if song is not None else candidate
        else:
            with self._host.session_factory() as session:
                # Exactly one selector was supplied and the other two are absent.
                song = playback_identity(session, cast(int, track_id))
            if song is None:
                raise PlaybackError(
                    "That track_id has no verified current song. Check the Library."
                )
            _verify_song(song, roots)
            file = song.path
        # An existing path under --library-root still works without a database.
        path_only = self._host.library_roots is not None and plex_track is None and song is None
        info = None if path_only else self._inventory_track(file)
        title = info.title if info is not None else None
        artist = info.artist if info is not None else None
        album = info.album if info is not None else None
        if plex_track is not None:
            title = title or plex_track.title
            artist = artist or plex_track.artist or plex_track.album_artist
            album = album or plex_track.album
        engine = self._host.engine()

        def verify_before_play() -> dict[str, object]:
            if song is None:
                return {}
            # Starting the player can take time. Check the name and the live file
            # again after setup, before handing the path to either player.
            with self._host.session_factory() as session:
                if candidate is not None and owners_of_name(session, candidate) != [song.track_id]:
                    raise PlaybackError("This name changed owners. Give the song's track_id.")
                if playback_identity(session, song.track_id) != song:
                    raise PlaybackError("The song changed during playback setup. Try again.")
            _verify_song(song, roots)
            if renamed and candidate is not None and not _missing(candidate):
                raise PlaybackError("The old name is in use again. Give the song's track_id.")
            return {"track_id": song.track_id, "played_path": str(file), "renamed": renamed}

        if chosen == "default_app":
            active = engine.status()["state"] in {"loading", "playing", "paused"}
            details = verify_before_play()
            if active:
                engine.stop()
                if song is not None:
                    verify_before_play()
            try:
                (self._host.opener or _startfile)(str(file))
            except OSError as exc:
                raise PlaybackError("Windows could not open the registered audio player.") from exc
            engine.note_external_open(file)
            ignored = [
                name
                for name, value in (
                    ("start_seconds", start_seconds),
                    ("preview_seconds", preview_seconds),
                )
                if value is not None
            ]
            return {
                **details,
                "player": "default_app",
                "state": "opened",
                "path": str(file),
                "rating_key": None if plex_track is None else plex_track.rating_key,
                "title": title,
                "artist": artist,
                "album": album,
                "ignored": ignored,
                "message": (
                    f"Opened {file.name} in the registered Windows audio player."
                    + (
                        " start_seconds and preview_seconds apply to the built-in player only."
                        if ignored
                        else ""
                    )
                ),
            }
        ffmpeg = self._host.settings().ffmpeg_executable if engine.needs_decoder(file) else "ffmpeg"
        request = PlaybackRequest(
            path=file,
            start_seconds=start_seconds,
            preview_seconds=preview_seconds,
            duration_seconds=None if info is None else info.duration_seconds,
            rating_key=None if plex_track is None else plex_track.rating_key,
            title=title,
            artist=artist,
            album=album,
            ffmpeg_executable=ffmpeg,
            cancelled=cancelled,
        )
        details = verify_before_play()
        return {**engine.play(request), **details}

    def _song_for_name(self, candidate: Path, *, missing: bool) -> PlaybackIdentity:
        with self._host.session_factory() as session:
            owners = owners_of_name(session, candidate)
            if len(owners) > 1:
                raise PlaybackError("More than one song used this name. Give the song's track_id.")
            song = playback_identity(session, owners[0]) if owners else None
        if song is None:
            raise PlaybackError("The selected song is no longer available. Check its track_id.")
        if not missing and normalize_path(candidate) != normalize_path(song.path):
            raise PlaybackError("The old name is in use again. Give the song's track_id.")
        return song

    def stop(self) -> dict[str, Any]:
        return self._host.engine().stop()

    def pause(self) -> dict[str, Any]:
        return self._host.engine().pause()

    def resume(self) -> dict[str, Any]:
        return self._host.engine().resume()

    def status(self) -> dict[str, Any]:
        status = self._host.engine().status()
        status["default_player"] = self._host.default_player
        return status

    def _roots(self) -> tuple[Path, ...]:
        if self._host.library_roots is not None:
            return self._host.library_roots
        settings = self._host.settings()
        with self._host.session_factory() as session:
            saved = RootRepository(session).list_roots()
        return available_mutation_roots(saved, settings)

    def _inventory_track(self, path: Path) -> InventoryTrack | None:
        with self._host.session_factory() as session:
            row = session.execute(
                select(
                    InventoryRecordModel.path,
                    InventoryRecordModel.title,
                    InventoryRecordModel.artist,
                    InventoryRecordModel.album,
                    InventoryRecordModel.duration_seconds,
                ).where(InventoryRecordModel.normalized_path == normalize_path(path))
            ).first()
        if row is None:
            return None
        return InventoryTrack(
            path=Path(row.path),
            title=row.title,
            artist=row.artist,
            album=row.album,
            duration_seconds=row.duration_seconds,
        )

    def _resolve_rating_key(self, rating_key: str) -> tuple[Path, PlexTrack]:
        key = str(rating_key).strip()
        if _RATING_KEY.fullmatch(key) is None:
            raise PlaybackError("A Plex rating key is a number.")
        try:
            _settings, client, mapper = self._host.plex()
            tracks = client.list_tracks_by_rating_keys([key])
        except PlexIntegrationError as exc:
            raise PlaybackError(str(exc)) from exc
        track = next((item for item in tracks if item.rating_key == key), None)
        if track is None:
            raise PlaybackError(f"Plex has no audio track with rating key {key}.")
        candidates: list[Path] = []
        for plex_path in track.file_paths or (track.file_path,):
            local = mapper.to_windows(plex_path)
            if local is not None:
                candidates.append(Path(str(local)))
        if not candidates:
            raise PlaybackError(
                f"Plex track {key} is outside the saved Windows-to-Plex mapping; it is not played."
            )
        for candidate in candidates:
            known = self._inventory_track(candidate)
            if known is not None:
                return known.path, track
        for candidate in candidates:
            if audio_file_problem(candidate) is None:
                return candidate, track
        raise PlaybackError(
            f"The file of Plex track {key} ({candidates[0].name}) is not available on this PC."
        )

    # ------------------------------------------------------------------ plex.track.links

    def track_links(
        self,
        *,
        paths: Sequence[str] | None = None,
        rating_keys: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        requested: list[tuple[str, str]] = [("path", str(item)) for item in paths or ()]
        requested += [("rating_key", str(item).strip()) for item in rating_keys or ()]
        if not 1 <= len(requested) <= MAX_LINK_ITEMS:
            raise ValueError(f"Give 1-{MAX_LINK_ITEMS} library paths and/or Plex rating keys.")
        try:
            settings, client, mapper = self._host.plex()
            server = client.status()
        except PlexIntegrationError as exc:
            raise ValueError(str(exc)) from exc
        machine_identifier = server.machine_identifier
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", machine_identifier):
            raise ValueError("Plex did not report its machine identifier; no link can be built.")
        found: dict[int, PlexTrack] = {}
        unresolved: list[dict[str, Any]] = []
        local_paths: dict[int, str] = {}

        keys = {
            index: value for index, (kind, value) in enumerate(requested) if kind == "rating_key"
        }
        for index, value in keys.items():
            if _RATING_KEY.fullmatch(value) is None:
                unresolved.append(_unresolved(index, "rating_key", value, "Not a rating key."))
        valid_keys = [value for value in keys.values() if _RATING_KEY.fullmatch(value)]
        if valid_keys:
            try:
                by_key = {
                    track.rating_key: track
                    for track in client.list_tracks_by_rating_keys(valid_keys)
                }
            except PlexIntegrationError as exc:
                raise ValueError(str(exc)) from exc
            for index, value in keys.items():
                if _RATING_KEY.fullmatch(value) is None:
                    continue
                track = by_key.get(value)
                if track is None:
                    unresolved.append(
                        _unresolved(index, "rating_key", value, "Plex has no audio track with it.")
                    )
                else:
                    found[index] = track

        expected: dict[int, str] = {}
        for index, (kind, value) in enumerate(requested):
            if kind != "path":
                continue
            reason = _path_reason(value)
            if reason is None:
                try:
                    expected[index] = normalize_plex_path(mapper.to_plex(value))
                    local_paths[index] = value
                except PlexIntegrationError:
                    reason = "Outside the saved Windows-to-Plex mapping."
            if reason is not None:
                unresolved.append(_unresolved(index, "path", value, reason))
        if expected:
            titles = self._titles(local_paths)
            distinct = PlexLocalFileProbe(getattr(mapper, "to_windows", None)).is_distinct_file
            try:
                tracks = client.list_tracks_for_paths(
                    cast(str, settings.plex_library_key),
                    path_titles={
                        plex_path: titles.get(index) for index, plex_path in expected.items()
                    },
                    allow_catalog_fallback=False,
                    distinct_file=distinct,
                )
            except PlexIntegrationError as exc:
                raise ValueError(str(exc)) from exc
            by_path = {track.matched_path: track for track in tracks if track.matched_path}
            for index, plex_path in expected.items():
                track = by_path.get(plex_path)
                if track is None or not plex_track_is_same_file(plex_path, track, distinct):
                    unresolved.append(
                        _unresolved(
                            index,
                            "path",
                            requested[index][1],
                            "Plex has no track at this path (not scanned yet, or not in Plex).",
                        )
                    )
                else:
                    found[index] = track

        items: list[dict[str, Any]] = []
        for index in sorted(found):
            kind, value = requested[index]
            track = found[index]
            plex_path = track.matched_path or track.file_path
            local = mapper.to_windows(plex_path)
            items.append(
                {
                    "index": index,
                    "input": value,
                    "input_kind": kind,
                    "rating_key": track.rating_key,
                    "title": track.title,
                    "artist": track.artist or track.album_artist,
                    "album": track.album,
                    "album_artist": track.album_artist,
                    "path": local_paths.get(index) or (None if local is None else str(local)),
                    **plex_track_link_urls(client.server_url, machine_identifier, track.rating_key),
                }
            )
        unresolved.sort(key=lambda item: int(item["index"]))
        return {
            "server": {
                "name": server.name,
                "machine_identifier": machine_identifier,
                "web_base_url": f"{client.server_url}/web/index.html",
            },
            "primary_link": PRIMARY_LINK,
            "requested_count": len(requested),
            "resolved_count": len(items),
            "unresolved_count": len(unresolved),
            "items": items,
            "unresolved": unresolved,
            "notes": dict(LINK_NOTES),
        }

    def _titles(self, local_paths: dict[int, str]) -> dict[int, str | None]:
        titles: dict[int, str | None] = {}
        for index, value in local_paths.items():
            known = self._inventory_track(Path(value))
            titles[index] = None if known is None else known.title
        return titles


def _path_reason(value: str) -> str | None:
    text = value.strip()
    if not text or "\x00" in text:
        return "Empty path."
    candidate = Path(text)
    if not candidate.is_absolute():
        return "Not an absolute path."
    if any(part in {".", ".."} for part in candidate.parts):
        return "The path contains '.' or '..'."
    return None


def _unresolved(index: int, kind: str, value: str, reason: str) -> dict[str, Any]:
    return {"index": index, "input": value, "input_kind": kind, "reason": reason}


def play_arguments(values: Mapping[str, Any]) -> dict[str, Any]:
    """``library.play`` arguments from a generic JSON object (CLI, ``operation_call``)."""

    def number(name: str) -> float | None:
        value = values.get(name)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a number.")
        return float(value)

    def text(name: str) -> str | None:
        value = values.get(name)
        if value is None:
            return None
        if isinstance(value, int) and not isinstance(value, bool) and name == "rating_key":
            return str(value)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string.")
        return value

    unknown = set(values) - {
        "path",
        "rating_key",
        "start_seconds",
        "preview_seconds",
        "player",
        "track_id",
        "follow_renames",
    }
    if unknown:
        raise ValueError(f"The playback request has an unknown argument: {sorted(unknown)[0]}")
    _check_selectors(values.get("track_id"), values.get("follow_renames", False))
    return {
        **{key: values[key] for key in ("track_id", "follow_renames") if key in values},
        "path": text("path"),
        "rating_key": text("rating_key"),
        "start_seconds": number("start_seconds"),
        "preview_seconds": number("preview_seconds"),
        "player": text("player"),
    }


def link_arguments(values: Mapping[str, Any]) -> dict[str, Any]:
    """``plex.track.links`` arguments: optional ``paths`` and ``rating_keys`` lists."""

    unknown = set(values) - {"paths", "rating_keys"}
    if unknown:
        raise ValueError(
            f"The Plex track link request has an unknown argument: {sorted(unknown)[0]}"
        )
    result: dict[str, Any] = {}
    for name in ("paths", "rating_keys"):
        value = values.get(name)
        if value is None:
            result[name] = None
            continue
        if not isinstance(value, list) or any(
            not (isinstance(item, str) and item.strip())
            and not (name == "rating_keys" and isinstance(item, int) and not isinstance(item, bool))
            for item in value
        ):
            raise ValueError(f"{name} must be a list of non-empty strings.")
        result[name] = [str(item) for item in value]
    return result
