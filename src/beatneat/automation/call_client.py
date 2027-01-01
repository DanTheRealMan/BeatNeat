"""One synchronous terminal call on the verified API writer, with no retry or fallback."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.db.writer_lease import LeaseHolder, WriterLease, live_holder_record

from .desktop_server import (
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopVersionMismatch,
    local_api_holder,
)

if TYPE_CHECKING:
    from .service import AutomationService


# These catalog reads leave the only copy of a plan in the previewing service.
_HELD_PREVIEWS: Final = frozenset(
    {"review.approve_all.preview", "artwork.embed.preview", "artwork.cover_only.preview"}
)
_COVER_EXECUTES: Final = frozenset(
    {"artwork.embed.execute", "artwork.cover_only.execute", "artwork.cover_only_batch.execute"}
)
_PREVIEW_AGAIN: Final = "Run the preview again so the server can handle both steps."
# A call returns when its work is done, as it did in the terminal's own process: an album or a
# folder can take longer than any short limit. A server that ends breaks the connection.
_ANSWER_TIMEOUT_SECONDS: Final = 24 * 60 * 60.0
_LEFT_EARLY: Final = (
    "Stopped waiting. The server goes on with the change. Check Activity before trying again."
)
_UNCERTAIN: Final = (
    "The change may have run. Check Activity before trying again. "
    "BeatNeat did not repeat the request."
)

# Operation inputs include lists of tracks, conversion scopes, nested run arguments
# and maps keyed by source file. Never guess from the text of a tag or a CSV heading.
_PATH_FIELDS: Final = frozenset(
    {
        "path",
        "paths",
        "root",
        "roots",
        "folder",
        "folders",
        "selected_files",
        "originals",
        "accept_uncertain_gaps",
        "accept_possible_loss",
        "playlist_successor",
        "decided_by",
        "reuse_from",
        "intake_folders",
        "plugin_folder",
        "plex_database_folder",
        "automation_token_file",
        "automation_playback_token_file",
    }
)
_PATH_PAIRS: Final = frozenset({"copies", "successors", "successor_paths"})
_OPERATION_PATHS: Final = {
    "library.export": "target",
    "library.saved_views.export": "target",
    "settings.profile.export": "target",
    "settings.profile.apply_import": "source",
    "maintenance.database.backup": "destination",
    "maintenance.database.compact": "destination",
    "maintenance.database.restore": "source",
}


def _require_absolute(value: object) -> None:
    if isinstance(value, str) and not Path(value).is_absolute():
        raise ValueError(
            "Use an absolute path for each file and folder in the operation. "
            "The API server may run in a different folder. No change started."
        )


def _check_paths(operation: str, arguments: dict[str, Any]) -> None:
    """Reject ambiguous paths without rewriting confirmations or changing the server's cwd."""
    for name, value in arguments.items():
        if name == "field_columns":  # column names supplied by the CSV, not argument names
            continue
        if isinstance(value, dict):
            if name in _PATH_PAIRS or name in {"artwork_choices", "rating_keys"}:
                for path in value:
                    _require_absolute(path)
            if name in _PATH_PAIRS or name == "keep":
                for path in value.values():
                    _require_absolute(path)
                continue
            nested = arguments.get("operation") if name == "arguments" else None
            _check_paths(nested if isinstance(nested, str) else operation, value)
            continue
        if name in {"ffmpeg_executable", "fingerprint_executable"} and isinstance(value, str):
            # Plain program names are found on PATH. A folder or drive is explicit.
            if any(marker in value for marker in ("/", "\\", ":")):
                _require_absolute(value)
            continue
        is_path = (
            name in _PATH_FIELDS
            or name == _OPERATION_PATHS.get(operation)
            or (
                name.endswith(("_path", "_paths", "_root", "_roots", "_directory"))
                and name != "plex_server_root"
            )
        )
        for item in value if isinstance(value, list) else (value,):
            if isinstance(item, dict):
                _check_paths(operation, item)
            elif is_path:
                _require_absolute(item)


def _connect(service: AutomationService, holder: LeaseHolder | None) -> DesktopServer:
    if holder is None:
        raise RuntimeError("The library is busy. No change started. Wait for writing to be free.")
    reason = holder.describe()
    if not holder.quiet_since:
        reason += " holds the database writer lease."
    advice = "Wait for writing to be free or close the program that holds it."
    if local_api_holder(holder):
        try:
            client = DesktopServer.connect(
                service.paths.database_path, holder, service._settings(), for_call=True
            )
            if client.write_refusal:
                raise DesktopVersionMismatch(client.write_refusal)
            return client
        except DesktopVersionMismatch:
            advice = "Update the terminal and server to the same version and restart the server."
        except (OSError, RuntimeError, ValueError):
            # Do not show a connection document, credential or an unverified HTTP reply.
            advice += (
                " Check the API server's published connection and library before using "
                "automation runs submit for a supported operation."
            )
    raise RuntimeError(f"Cannot write. {reason} No change started. {advice}")


def call_server(
    service: AutomationService,
    operation: str,
    arguments: dict[str, Any],
    writer: WriterLease | None,
) -> dict[str, Any] | None:
    """Return None only when the terminal itself should run this operation."""

    if writer is not None:
        if writer.held:
            return None
        holder = writer.other_holder_record
    elif operation in _HELD_PREVIEWS:
        holder = live_holder_record(service.paths.database_path)
        if not local_api_holder(holder):
            return None
    else:
        return None

    client = _connect(service, holder)
    _check_paths(operation, arguments)
    print(
        "automation call: Sending this request to the local API server.",
        file=sys.stderr,
        flush=True,
    )
    try:
        result = client.call(operation, arguments, timeout=_ANSWER_TIMEOUT_SECONDS)
    except KeyboardInterrupt:
        raise RuntimeError(_LEFT_EARLY) from None
    except DesktopServerDisconnected:
        raise RuntimeError(_UNCERTAIN) from None
    except DesktopServerRefused as exc:
        if exc.status >= 500 and exc.status != 503:
            raise RuntimeError(_UNCERTAIN) from None
        if exc.status == 400 and operation in _COVER_EXECUTES:
            raise RuntimeError(f"{exc} {_PREVIEW_AGAIN}") from None
        raise
    if operation == "review.approve_all.confirmed" and result.get("status") == "preview_expired":
        print(f"automation call: {_PREVIEW_AGAIN}", file=sys.stderr)
    return result
