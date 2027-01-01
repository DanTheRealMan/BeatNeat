"""The operations of the Playlists page: ``library.playlists.list``, ``.read`` and
``library.playlists.arrange.*`` (0.9.11).

They check the arguments of the generic call and hand over to
``application/playlist_arranger.PlaylistArranger``. Playlists are named as the list names them
(``plex:41``, ``file:C:\\Music\\Drive.m3u8``), entries by the ``entry`` of a reading.
``automation/playlist_arrange_http.py`` adds the HTTP routes and the MCP tools.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from secrets import randbits
from typing import TYPE_CHECKING, Any, Final, cast

from beatneat.application.playlist_arranger import PlaylistArranger
from beatneat.application.playlist_contract import (
    ArrangeRequest,
    Choice,
    Document,
    PlaylistControls,
    PlaylistRef,
    PlaylistWriter,
    SpreadBy,
)
from beatneat.domain.playlist_arrange import DEFAULT_STRENGTH, ArrangeOptions

if TYPE_CHECKING:
    from beatneat.application.playlist_file_writer import PlaylistFileSettings
    from beatneat.application.playlist_jriver_copies import JRiverCopies
    from beatneat.automation.service import AutomationService

_BLOCKED: Final = (
    "`blocked` (null, or `code`, `reason`, `help`, `copy`: whether an ordinary copy can be "
    "arranged instead, and `change_id` of a change that must be finished first)"
)
_RESULT: Final = (
    "`status` (`applied`, `undone`, `kept`, `interrupted`, `stopped` or `refused`), `message`, "
    "`help`, `change_id`, `entries` (the entry IDs now, in the playlist's order) and `choices` "
    "(what can be done next)"
)

# (name, description, flags of the catalog row)
PLAYLIST_ARRANGE_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.playlists.list",
        "List the music playlists in Plex and the playlist files of the Library's folders. "
        "Result: `playlists` (`playlist`: its name for the other operations, `program`, `name`, "
        f"`songs`, null when not counted, `place` and {_BLOCKED}), and `problems`: the programs "
        "whose playlists may be missing, with the reason. The files are those of the last check "
        "for new playlists (`library.playlists.check.status`). Safety: read-only.",
        {"uses_network": True},
    ),
    (
        "library.playlists.read",
        "Read one playlist as it is now. Arguments: `playlist` from `library.playlists.list`, "
        "optional `spread_by` (`artist`, `album`, `genre`, `decade` or `mood`; default "
        "`artist`), `offset` and `limit` (1 to 10,000, default 100). Result: `digest`, `songs`, "
        f"{_BLOCKED}, `unknown` (songs without the `spread_by` fact, which are not kept apart), "
        "`outside_library`, `spacing` (how close songs of one group stand now) and `entries`. "
        "Repeats share a `song`. Different playback options distinguish excerpts of one file. "
        "Entries can include `start_time` and `stop_time` in seconds as text. Entry IDs "
        "hold as long as `digest` stays the same: when it differs from the page before, read "
        "again from `offset` 0. A playlist file outside the folders BeatNeat knows is `blocked`. "
        "Safety: read-only.",
        {"uses_network": True},
    ),
    (
        "library.playlists.arrange.preview",
        "Preview a new order for 1 to 100 playlists. Arguments: `playlists` (names, or objects "
        "with `playlist`, `digest` and `pinned` entry IDs of that reading, and `copy_name` for "
        "a new ordinary playlist instead of a change), and at least one of `remove_repeats` "
        "(with `keep`: `first` or `last`), `shuffle` and `spread` (with `spread_by` and "
        "`strength` from 0 to 100, default 70). Optional: `seed` (drawn and returned if absent) "
        "and `include_order`. Pins keep numbers that still exist. Result: for each playlist "
        "a `status` (`ready`, `unchanged` or `blocked`), `moved` (songs with new numbers), "
        "`leaves` (repeats removed), "
        "the spacing before and after, how the change will be made, and a one-hour "
        "`confirmation_id` when ready. Safety: stores a preview without changing a playlist.",
        {"mutates_database": True, "uses_network": True},
    ),
    (
        "library.playlists.arrange.execute",
        "Make the previewed changes, one playlist after the other. Arguments: "
        "`confirmation_ids` from `library.playlists.arrange.preview`. Result: `all_applied`, "
        f"and for each playlist {_RESULT}. Safety: reads each playlist again and refuses it "
        "when anything changed since its preview; keeps the old order before the first write; a "
        "playlist that fails or stops leaves the results of the others as they are. The change "
        "ID is the first 32 characters of the confirmation ID.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "preview_id",
        },
    ),
    (
        "library.playlists.arrange.undo",
        "Put the old order of an arranged playlist back, or take back the copy it made. Arguments: "
        f"`change_id`. Result: {_RESULT}. Safety: only for a finished change, and only when the "
        "playlist is still as that change left it.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "operation_id",
        },
    ),
    (
        "library.playlists.arrange.resolve",
        "Decide about a change of a playlist that stopped before it was finished. Arguments: "
        "`change_id` and `choice`: `continue`, `put_back` (the old order) or `keep` (leave the "
        f"playlist as it is now). Result: {_RESULT}. Safety: only the choices the change "
        "offers, after reading the playlist again.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "operation_id",
        },
    ),
    (
        "library.playlists.arrange.changes",
        "List the arranged playlists' changes: every unfinished one first, then the newest. "
        "Arguments: optional `limit` (1 to 500, default 50). Result: `changes` (`change_id`, "
        "`playlist`, `name`, `copy_name`, `copy_program`: `jriver` for a copy that is a playlist "
        "in JRiver, else null, `state`: `open`, `done`, `undone` or `closed`, "
        "`changed_at`, `message` and `choices`). Safety: read-only.",
        {},
    ),
)


def playlist_writers(service: AutomationService) -> tuple[PlaylistWriter, ...]:
    """The programs whose playlists can be changed. Without its writer a program's playlists can
    be read and previewed, and the preview says that they can't be changed yet."""

    from beatneat.application.playlist_file_writer import PlaylistFileWriter
    from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    def keep_writing() -> None:
        lease = service.writer_lease
        if lease is not None and not lease.renew():
            raise WriterLeaseUnavailableError("Another BeatNeat program writes now.")

    return (
        PlexPlaylistWriter(service.session_factory, service._configured_plex, keep_writing),
        PlaylistFileWriter(service.session_factory, playlist_file_settings(service)),
    )


def playlist_file_settings(service: AutomationService) -> PlaylistFileSettings:
    """What a write of a playlist file needs from this service."""

    from beatneat.application.playlist_file_writer import PlaylistFileSettings
    from beatneat.automation.playlist_recipe_files import playlist_file_permit, queue_playlist_scan

    def written(change_id: str) -> None:
        queue_playlist_scan(service, change_id)

    return PlaylistFileSettings(service._settings, lambda: playlist_file_permit(service), written)


def playlist_jriver(service: AutomationService) -> JRiverCopies | None:
    """0.9.12: the copies in JRiver (None: this service has no JRiver)."""

    from beatneat.application.playlist_copy_memory import CopyMemory
    from beatneat.application.playlist_jriver_copies import JRiverCopies

    jriver = service.media_server_operations.jriver
    if jriver is None:
        return None
    return JRiverCopies(jriver.follow_up, CopyMemory(service.session_factory))


def playlist_arranger(service: AutomationService, operation: str) -> PlaylistArranger:
    from beatneat.application.playlist_sources import (
        PlaylistFileSource,
        PlexPlaylistSource,
        library_facts,
    )
    from beatneat.automation.plex_playlist_operations import playlist_writer
    from beatneat.db.m3u_previews import SavedArrangements

    factory, jriver = service.session_factory, playlist_jriver(service)
    return PlaylistArranger(
        (PlexPlaylistSource(factory, service._configured_plex), PlaylistFileSource(factory)),
        playlist_writers(service),
        SavedArrangements(factory),
        library_facts(factory),
        lambda: playlist_writer(service, operation, "Playlists"),
        () if jriver is None else (jriver,),
    )


# ---- the calls ----------------------------------------------------------------------------------
# ``values``: the generic call's arguments. ``hooks``: a run's callbacks, or none.
def playlists_list(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return arranger.listing(PlaylistControls(**hooks))


def playlists_read(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return arranger.read(
        PlaylistRef.parse(_required_string(values, "playlist")),
        spread_by=_spread_by(values.get("spread_by")),
        offset=_number(values, "offset", 0),
        limit=_number(values, "limit", 100),
        controls=PlaylistControls(**hooks),
    )


def playlists_preview(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    if values.get("keep") not in (None, "first", "last"):
        raise ValueError("keep is first or last.")
    _look_again(arranger)
    # Without a seed the server draws one and answers with it.
    drawn = randbits(32) if values.get("seed") is None else 0
    options = ArrangeOptions(
        remove_repeats=_flag(values, "remove_repeats"),
        keep="last" if values.get("keep") == "last" else "first",
        shuffle=_flag(values, "shuffle"),
        spread=_flag(values, "spread"),
        strength=_number(values, "strength", DEFAULT_STRENGTH),
        seed=_number(values, "seed", drawn),
    )
    return arranger.preview(
        [_request(item) for item in _object_list(values, "playlists")],
        options,
        spread_by=_spread_by(values.get("spread_by")),
        include_order=_flag(values, "include_order"),
        controls=PlaylistControls(**hooks),
    )


def playlists_execute(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return arranger.execute(_string_list(values, "confirmation_ids"), PlaylistControls(**hooks))


def playlists_undo(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    change_id = _required_string(values, "change_id")
    return arranger.settle(change_id, "undo", PlaylistControls(**hooks))


def playlists_resolve(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    choice = _required_string(values, "choice")
    if choice not in {"continue", "put_back", "keep"}:
        raise ValueError("choice is continue, put_back or keep.")
    change_id = _required_string(values, "change_id")
    return arranger.settle(change_id, cast("Choice", choice), PlaylistControls(**hooks))


def playlists_changes(
    arranger: PlaylistArranger, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return arranger.changes(_number(values, "limit", 50))


def _look_again(arranger: PlaylistArranger) -> None:
    """Say what became of the playlists whose change ended while Plex could still change them, when
    that time is over and this process may write."""

    from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    writer = arranger.writers.get("plex")
    if isinstance(writer, PlexPlaylistWriter) and writer.looks_due():
        with suppress(WriterLeaseUnavailableError), arranger.writing():
            writer.look_again()


# ---- the arguments ------------------------------------------------------------------------------
def _flag(values: Mapping[str, Any], name: str) -> bool:
    value = values.get(name)
    if value is not None and type(value) is not bool:
        raise ValueError(f"{name} is true or false.")
    return value is True


def _number(values: Mapping[str, Any], name: str, default: int) -> int:
    value = values.get(name)
    if value is not None and type(value) is not int:
        raise ValueError(f"{name} is a whole number.")
    return default if value is None else value


def _spread_by(value: object) -> SpreadBy:
    """The arranger refuses any other word."""

    return cast("SpreadBy", "artist" if value is None else value)


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} is missing.")
    return value


def _required_string(values: Mapping[str, Any], name: str) -> str:
    return _text(values.get(name), name)


def _object_list(values: Mapping[str, Any], name: str) -> list[Any]:
    value = values.get(name)
    if not isinstance(value, list):
        raise ValueError(f"{name} is a list.")
    return value


def _string_list(values: Mapping[str, Any], name: str) -> tuple[str, ...]:
    return _texts(values.get(name), name)


def _texts(value: object, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{name} is a list of texts.")
    return tuple(value)


def _request(value: object) -> ArrangeRequest:
    if isinstance(value, str):
        return ArrangeRequest(PlaylistRef.parse(value))
    if not isinstance(value, Mapping) or value.keys() - {
        "playlist",
        "digest",
        "pinned",
        "copy_name",
    }:
        raise ValueError(
            "Each of playlists is a name, or playlist with digest, pinned and copy_name."
        )
    digest, copy_name = value.get("digest"), value.get("copy_name")
    return ArrangeRequest(
        PlaylistRef.parse(value.get("playlist")),
        None if digest is None else _text(digest, "digest"),
        _texts(value.get("pinned"), "pinned"),
        None if copy_name is None else _text(copy_name, "copy_name"),
    )


PLAYLIST_ARRANGE_CALLS: Final = {
    "library.playlists.list": playlists_list,
    "library.playlists.read": playlists_read,
    "library.playlists.arrange.preview": playlists_preview,
    "library.playlists.arrange.execute": playlists_execute,
    "library.playlists.arrange.undo": playlists_undo,
    "library.playlists.arrange.resolve": playlists_resolve,
    "library.playlists.arrange.changes": playlists_changes,
}

__all__ = [
    "PLAYLIST_ARRANGE_CALLS",
    "PLAYLIST_ARRANGE_CATALOG",
    "playlist_arranger",
    "playlist_writers",
    "playlists_changes",
    "playlists_execute",
    "playlists_list",
    "playlists_preview",
    "playlists_read",
    "playlists_resolve",
    "playlists_undo",
]
