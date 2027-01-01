"""The host-safe playback MCP server: ``beatneat automation mcp --playback-only`` (0.7.47).

A claude.ai page reaches local tools only through the Claude desktop app's MCP host bridge, and
the full MCP server is the wrong thing to run there: it takes the database writer lease (a
second instance beside the sole-writer API server would run read-only and compete for it),
upgrades the schema and runs startup recovery. This server:

* exposes four tools and nothing else: ``library_play``, ``library_play_stop``,
  ``library_play_status`` and ``plex_track_links`` (the shared
  :class:`~beatneat.automation.playback_operations.PlaybackOperations`);
* never constructs :class:`~beatneat.db.writer_lease.WriterLease`, never runs migrations or
  startup recovery, never imports the automation service;
* opens the inventory database lazily and read-only (SQLite ``mode=ro`` plus
  ``PRAGMA query_only=ON``), and with ``--library-root`` not at all for a path-only play;
* defaults to ``player=default_app`` (the Windows registered player, ``os.startfile``);
  ``--player builtin`` uses the in-process Qt player instead.

It writes nothing but temporary WAV files under ``<cache>/temp/playback`` when the built-in
player decodes an APE file. A running instance holds the virtual environment's
``beatneat.exe`` open, like any other BeatNeat process.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, ValidationError
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from beatneat import __version__
from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.audio.playback import PlaybackEngine, playback_temp_root, shared_engine
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.argument_requests import check_tool_arguments, say_what_tools_know
from beatneat.automation.argument_rules import check_arguments
from beatneat.automation.mcp_installation import track_read_only_tools
from beatneat.automation.playback_operations import (
    PlaybackHost,
    PlaybackOperations,
    PlayerChoice,
    configured_plex,
    link_arguments,
    play_arguments,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db import sqlite_library
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY
from beatneat.db.sqlite_uri import sqlite_file_uri

PLAYBACK_ONLY_TOOLS: Final[tuple[str, ...]] = (
    "library_play",
    "library_play_stop",
    "library_play_status",
    "plex_track_links",
)
PLAYBACK_ONLY_OPERATIONS: Final[tuple[str, ...]] = (
    "library.play",
    "library.play.stop",
    "library.play.status",
    "plex.track.links",
)


def read_only_database_engine(database_path: Path) -> Engine:
    """A SQLAlchemy engine whose every connection is SQLite ``mode=ro`` and ``query_only``."""

    if not database_path.is_file():
        raise ValueError(f"The BeatNeat database does not exist: {database_path}")
    uri = sqlite_file_uri(database_path.absolute(), mode="ro")

    def connect() -> sqlite3.Connection:
        connection = sqlite_library.connect(uri, uri=True, check_same_thread=False, timeout=5.0)
        connection.execute("PRAGMA query_only=ON")
        return connection

    return create_engine(
        "sqlite://",
        creator=connect,
        poolclass=NullPool,
        future=True,
        module=sqlite_library.dbapi(),
    )


class ReadOnlySessionFactory:
    """Opens the read-only engine on first use; callable like a ``sessionmaker``."""

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path
        self._lock = threading.Lock()
        self._engine: Engine | None = None
        self._factory: sessionmaker[Session] | None = None

    @property
    def opened(self) -> bool:
        return self._engine is not None

    def __call__(self) -> Session:
        with self._lock:
            if self._factory is None:
                self._engine = read_only_database_engine(self._database_path)
                self._factory = sessionmaker(bind=self._engine, future=True)
            return self._factory()

    def dispose(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
            self._engine = None
            self._factory = None


def load_settings(session: Session) -> UserSettings:
    """The saved settings; fields a newer version added are ignored rather than refused."""

    raw = session.scalar(
        select(AppSettingModel.value).where(AppSettingModel.key == USER_SETTINGS_KEY)
    )
    if raw is None:
        return UserSettings()
    try:
        return UserSettings.model_validate_json(raw)
    except ValidationError:
        document = json.loads(raw)
        known = {key: value for key, value in document.items() if key in UserSettings.model_fields}
        return UserSettings.model_validate_json(json.dumps(known))


class PlaybackOnlyService:
    """``library.play`` / ``.stop`` / ``.status`` and ``plex.track.links``, without a writer."""

    def __init__(
        self,
        paths: AppPaths,
        *,
        default_player: PlayerChoice = "default_app",
        library_roots: Sequence[Path] | None = None,
        engine: PlaybackEngine | None = None,
        session_factory: ReadOnlySessionFactory | None = None,
        plex: Callable[[], tuple[UserSettings, PlexClient, PlexPathMapper]] | None = None,
    ) -> None:
        self.paths = paths
        self.activity = ActivityRegistry()
        self.default_player: PlayerChoice = default_player
        self.session_factory = session_factory or ReadOnlySessionFactory(paths.database_path)
        self._engine = engine
        roots = None
        if library_roots is not None:
            roots = tuple(Path(item).absolute() for item in library_roots)
            missing = [str(item) for item in roots if not item.is_dir()]
            if missing:
                raise ValueError(f"--library-root is not a folder: {missing[0]}")
        self._operations = PlaybackOperations(
            PlaybackHost(
                session_factory=self.session_factory,
                settings=self._settings,
                plex=plex or self._plex,
                engine=self._playback_engine,
                default_player=default_player,
                library_roots=roots,
            )
        )

    def _settings(self) -> UserSettings:
        with self.session_factory() as session:
            return load_settings(session)

    def _plex(self) -> tuple[UserSettings, PlexClient, PlexPathMapper]:
        return configured_plex(self._settings())

    def _playback_engine(self) -> PlaybackEngine:
        if self._engine is None:
            self._engine = shared_engine(playback_temp_root(self.paths.cache_dir))
        return self._engine

    def play_library_track(
        self,
        *,
        path: str | None = None,
        rating_key: str | None = None,
        start_seconds: float | None = None,
        preview_seconds: float | None = None,
        player: str | None = None,
        track_id: int | None = None,
        follow_renames: bool = False,
    ) -> dict[str, Any]:
        return self._operations.play(
            path=path,
            rating_key=rating_key,
            start_seconds=start_seconds,
            preview_seconds=preview_seconds,
            player=player,
            track_id=track_id,
            follow_renames=follow_renames,
        )

    def stop_playback(self) -> dict[str, Any]:
        return self._operations.stop()

    def playback_status(self) -> dict[str, Any]:
        return self._operations.status()

    def plex_track_links(
        self, *, paths: Sequence[str] | None = None, rating_keys: Sequence[str] | None = None
    ) -> dict[str, Any]:
        return self._operations.track_links(paths=paths, rating_keys=rating_keys)

    def invoke(self, operation: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The four playback operations by name; every other operation is refused."""

        if operation in PLAYBACK_ONLY_OPERATIONS:
            check_arguments(operation, arguments)
        values = dict(arguments or {})
        if operation == "library.play":
            return self.play_library_track(**play_arguments(values))
        if operation == "library.play.stop":
            return self.stop_playback()
        if operation == "library.play.status":
            return self.playback_status()
        if operation == "plex.track.links":
            return self.plex_track_links(**link_arguments(values))
        raise ValueError(
            f"The playback-only server offers only {', '.join(PLAYBACK_ONLY_OPERATIONS)}; "
            f"{operation} is not available here."
        )

    def close(self) -> None:
        if self._engine is not None:
            self._engine.close()
        self.session_factory.dispose()


def add_playback_tools(server: MCPServer, service: Any, *, controls: bool) -> None:
    """Register the playback tools; ``controls`` adds pause and resume (full server)."""

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        )
    )
    def library_play(
        path: str | None = None,
        rating_key: str | None = None,
        start_seconds: float | None = None,
        preview_seconds: float | None = None,
        player: Literal["builtin", "default_app"] | None = None,
        track_id: Annotated[int | None, Field(strict=True, ge=1, le=2**63 - 1)] = None,
        follow_renames: StrictBool = False,
    ) -> dict[str, Any]:
        """Play one library track on this PC (changes no file, database row or Plex item).

        Give exactly one of ``path``, BeatNeat's ``track_id`` or a Plex ``rating_key``.
        Only files inside the library roots can play. If a path is missing, BeatNeat can
        report the verified path after a rename without starting playback.
        Set ``follow_renames`` only with a path to play a unique match in the same call.
        If another song uses the old path, this option refuses playback. Request the song
        you want by ``track_id`` alone.
        ``player``: ``builtin`` (in-process, one track at a time; ``start_seconds``, and
        ``preview_seconds`` 1-600 played from about one third in by default) or
        ``default_app`` (the Windows registered player, whole file). Default: this server's.
        """

        options: dict[str, Any] = {}
        if track_id is not None:
            options["track_id"] = track_id
        if follow_renames:
            options["follow_renames"] = follow_renames
        return service.play_library_track(  # type: ignore[no-any-return]
            path=path,
            rating_key=rating_key,
            start_seconds=start_seconds,
            preview_seconds=preview_seconds,
            player=player,
            **options,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_play_stop() -> dict[str, Any]:
        """Stop the built-in player (nothing else changes)."""

        return service.stop_playback()  # type: ignore[no-any-return]

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_play_status() -> dict[str, Any]:
        """What the built-in player is doing: state, path, rating key, position, duration."""

        return service.playback_status()  # type: ignore[no-any-return]

    if controls:

        @server.tool(
            annotations=ToolAnnotations(
                read_only_hint=False, destructive_hint=False, idempotent_hint=True
            )
        )
        def library_play_pause() -> dict[str, Any]:
            """Pause the built-in player."""

            return service.pause_playback()  # type: ignore[no-any-return]

        @server.tool(
            annotations=ToolAnnotations(
                read_only_hint=False, destructive_hint=False, idempotent_hint=True
            )
        )
        def library_play_resume() -> dict[str, Any]:
            """Resume the paused built-in player."""

            return service.resume_playback()  # type: ignore[no-any-return]

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_track_links(
        paths: list[str] | None = None, rating_keys: list[str] | None = None
    ) -> dict[str, Any]:
        """Links that open 1-500 tracks (library paths and/or rating keys) in Plex; no token.

        ``plex_web_url`` (this server's Plex Web on the LAN) is the primary link,
        ``app_plex_url`` (app.plex.tv) the secondary; ``plexamp_url`` is always null. Use them
        as plain ``<a target="_blank">`` links; unresolved inputs are listed with a reason.
        """

        return service.plex_track_links(  # type: ignore[no-any-return]
            paths=paths, rating_keys=rating_keys
        )


def create_playback_mcp_server(service: PlaybackOnlyService) -> MCPServer:
    """The four-tool playback server; it never writes media, the database or Plex."""

    server = MCPServer(
        name="beatneat-playback",
        title="BeatNeat playback",
        version=__version__,
        description=(
            "Play BeatNeat library tracks on this PC and build Plex links. Read-only: no "
            "media, database or Plex change."
        ),
        instructions=(
            "library_play plays a track on this PC (default: the Windows registered player); "
            "library_play_stop and library_play_status control the built-in player; "
            "plex_track_links returns links that open tracks in Plex. Paths must be inside the "
            "saved library roots."
        ),
    )
    add_playback_tools(server, service, controls=False)
    track_read_only_tools(server, service.activity)
    check_tool_arguments(server)
    say_what_tools_know(server)
    return server
