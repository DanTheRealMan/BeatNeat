"""Which catalog operation each typed MCP tool and dedicated HTTP route runs (0.7.69).

Every catalog operation is reachable through MCP ``operation_call``, ``POST
/v1/operations/{operation}``. Most are also available through ``beatneat automation call``.
The terminal uses a single command for approval sessions in ``CLI_SESSION_COMMANDS``. Most
operations have a typed MCP
tool (named after the operation, dots as underscores, or its words in another order) and a
dedicated HTTP route (``/v1/`` + the operation's path, ``-`` for ``_``). This module names the
routes that do not follow that convention (``ROUTE_OPERATIONS``) and the operations that are
deliberately reachable only through the generic interfaces, with the reason
(``GENERIC_ONLY_OPERATIONS``).

The activity registry names a request after its operation through ``route_operation`` (before
0.7.69 the 31 unconventional routes showed as ``METHOD /route`` in ``system.activity``), and the
generated parity tests compare the catalog, the dispatch, the tools and the routes with it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from beatneat.automation.acoustid_link_contract import ACOUSTID_LINK_OPERATIONS

# One running process owns the link for all three steps.
CLI_SESSION_COMMANDS: Final[Mapping[str, str]] = dict.fromkeys(
    ACOUSTID_LINK_OPERATIONS, "automation acoustid-link"
)

SETUP_DESKTOP_ONLY: Final = (
    "Only a person at the Windows desktop can confirm a managed installation of the pinned "
    "fpcalc program in first run or Settings, or ffmpeg in Settings. Calling clients cannot "
    "install programs. They can save a program path with settings.update, add folders with "
    "library.roots.add and request account approval with settings.acoustid.link.start."
)
DATA_FOLDER_MOVE_DESKTOP_ONLY: Final = (
    "Only a person at the desktop can confirm moving this computer's library folder. "
    "Review and recycling of an interrupted Back up first copy also require the local "
    "desktop selection and the computer's Recycle Bin. "
    "The desktop must hold the exclusive startup lock before opening a library. "
    "Calling clients use a running server or command that holds a reader lock."
)
# This Review interaction requires consent through the active desktop selection and a browser.
GEMINI_REVIEW_DESKTOP_ONLY: Final = (
    "Gemini grounded results are available only for the current Review selection. The desktop "
    "opens the one-time page after a separate user action. MCP, API and CLI calling clients use "
    "the research-report operation for providers that support durable results."
)
MEDIA_SERVER_CREDENTIAL_DESKTOP_ONLY: Final = (
    "The local Settings dialog writes directly to the operating-system credential store. "
    "Calling clients configure addresses and folder mappings with settings.update. "
    "The operating-system credential stays on the server host."
)
# 0.8.63 (answer C5): the owner approves a self-signed certificate once, after seeing it.
MEDIA_SERVER_CERTIFICATE_DESKTOP_ONLY: Final = (
    "The owner approves one exact self-signed certificate after the desktop Test shows its "
    "fingerprint, subject, validity and names. Calling clients read the certificate through "
    "media_servers.jriver.test and can remove a trusted certificate with settings.update."
)
WHY_PANE_DESKTOP_ONLY: Final = (
    "The fold and divider belong to the desktop workspace. Calling clients get the same structured "
    "explanation through review.why.get and can set the desktop's startup preference."
)
PAST_SWAP_SAMPLES_DESKTOP_ONLY: Final = (
    "The active desktop plays short clips through its local player and verifies managed recovery "
    "from the saved swap's removal receipt. Calling clients can list and preview the proposals "
    "through library.duplicates.reaudit. Recovery audio is available through the desktop player."
)

INBOX_LIMIT_DESKTOP_ONLY: Final = (
    "Only the desktop can confirm the displayed songs above a folder's daily limit. "
    "The other interfaces can list the arrivals but cannot grant permission."
)

RECOGNITION_APPROVAL_DESKTOP_ONLY: Final = (
    "Sending an excerpt requires completing playback of its exact bytes and granting "
    "permission in the desktop dialog. Calling clients can read attributed evidence through "
    "review.recognition.get."
)
LASTFM_COVERS_DESKTOP_ONLY: Final = (
    "Turning on Last.fm covers requires a person to review the image terms in desktop "
    "Settings. Calling clients may read the setting, keep it on or switch it off. "
    "Profile imports skip any switch from off to on and report it in warnings."
)
RECOGNITION_SETTINGS_DESKTOP_ONLY: Final = (
    "Saving the AudD pilot choice, per-lookup quote or spending limit requires a desktop "
    "Settings confirmation that shows the resulting quote, limit and lookup count. "
    "Calling clients can read those settings with settings.get."
)

# Dedicated routes whose path does not spell their operation.
ROUTE_OPERATIONS: Final[Mapping[tuple[str, str], str]] = {
    ("GET", "/v1/library/roots"): "library.roots.list",
    ("POST", "/v1/library/roots"): "library.roots.add",
    ("DELETE", "/v1/library/roots"): "library.roots.remove",
    ("GET", "/v1/library/inventory"): "library.inventory.list",
    ("GET", "/v1/library/inventory/item"): "library.inventory.get",
    ("GET", "/v1/library/pipeline-summary"): "library.pipeline.summary",
    ("GET", "/v1/library/jobs"): "library.jobs.list",
    ("POST", "/v1/library/jobs/{job_id}/resume"): "library.jobs.resume",
    ("GET", "/v1/library/provider-retries"): "library.provider_retries.status",
    (
        "POST",
        "/v1/library/provider-retries/prune/preview",
    ): "library.provider_retries.preview_prune",
    ("POST", "/v1/library/provider-retries/prune/execute"): "library.provider_retries.prune",
    ("POST", "/v1/library/rename/undo/{operation_id}"): "library.rename.undo",
    ("POST", "/v1/library/rename/undo/{operation_id}/preview"): "library.rename.undo.preview",
    ("GET", "/v1/review"): "review.queue.list",
    ("GET", "/v1/review/damaged-sources"): "review.damaged_sources.list",
    ("GET", "/v1/review/candidates"): "review.candidates.list",
    ("GET", "/v1/review/dossier/{candidate_id}"): "review.dossier.get",
    # 0.8.25 (part W): the structured why of one proposal.
    ("GET", "/v1/review/why"): "review.why.get",
    ("GET", "/v1/review/release-corroboration"): "review.release_corroboration.get",
    ("GET", "/v1/review/proposal-quality"): "review.proposal_quality.audit",
    ("POST", "/v1/review/undo/{operation_id}"): "review.undo",
    ("POST", "/v1/review/bulk-undo/{operation_id}"): "review.bulk_undo",
    ("POST", "/v1/artwork/undo/{operation_id}"): "artwork.undo",
    ("POST", "/v1/artwork/cover-only/batch/execute"): "artwork.cover_only_batch.execute",
    ("GET", "/v1/artwork/cover-retries"): "artwork.cover_retries.list",
    ("GET", "/v1/duplicates"): "duplicates.groups.list",
    ("POST", "/v1/duplicates/verify/{fingerprint_digest}"): "duplicates.verify",
    # 0.8.10: the same check of named files.
    ("POST", "/v1/duplicates/verify"): "duplicates.verify",
    ("POST", "/v1/duplicates/restore/{operation_id}"): "duplicates.restore",
    ("GET", "/v1/history"): "history.list",
    ("GET", "/v1/capabilities"): "system.capabilities",
    ("GET", "/v1/settings"): "settings.get",
    ("PATCH", "/v1/settings"): "settings.update",
    ("GET", "/v1/settings/presets"): "settings.presets",
    ("GET", "/v1/settings/profiles"): "settings.profile.named.list",
    ("POST", "/v1/settings/profiles"): "settings.profile.named.save",
    ("POST", "/v1/settings/profiles/preview-load"): "settings.profile.named.preview_load",
    ("POST", "/v1/settings/profiles/load"): "settings.profile.named.load",
    ("GET", "/v1/plex/libraries"): "plex.libraries.list",
    ("GET", "/v1/plex/followup"): "plex.followup.get",
    ("POST", "/v1/plex/misfiled"): "plex.misfiled.list",
    ("GET", "/v1/library/artist-names/overrides"): "library.artist_names.overrides.list",
    ("POST", "/v1/library/artist-names/overrides"): "library.artist_names.overrides.set",
    ("POST", "/v1/library/artist-names/authority"): "library.artist_names.authority.list",
    ("POST", "/v1/plex/track-links"): "plex.track.links",
    # 0.7.78: operation runs (POST /v1/operations/runs/submit follows the convention).
    ("GET", "/v1/operations/runs"): "operations.runs.list",
    ("GET", "/v1/operations/runs/{run_id}"): "operations.runs.get",
    ("POST", "/v1/operations/runs/{run_id}/cancel"): "operations.runs.cancel",
    ("POST", "/v1/operations/runs/{run_id}/pause"): "operations.runs.pause",
    # 0.8.61: the deprecated alias of pause (Stop is Pause now).
    ("POST", "/v1/operations/runs/{run_id}/stop"): "operations.runs.stop",
    ("POST", "/v1/operations/runs/{run_id}/resume"): "operations.runs.resume",
}
# Typed MCP tools whose name does not spell their operation.
TOOL_OPERATIONS: Final[Mapping[str, str]] = {
    "duplicates_list": "duplicates.groups.list",
    "library_add_root": "library.roots.add",
    "library_remove_root": "library.roots.remove",
    "review_list": "review.queue.list",
}
# MCP tools that run no single catalog operation.
NON_OPERATION_TOOLS: Final = frozenset({"operation_call"})

# 0.8.62 (T0913): Review in a browser. Its native launch broker and the two routes beside it
# serve one API server's in-memory browser sessions to the desktop and the terminal: they run no
# catalog operation and have no MCP tool (an MCP server is another process, with no browser
# sessions). The browser's own routes (the cookie exchange, the pages, the update stream) are on
# Review's own loopback listener, not on this API.
BROWSER_REVIEW_ROUTES: Final = frozenset(
    {
        ("POST", "/v1/review-browser/launch"),
        ("GET", "/v1/review-browser/status"),
        ("POST", "/v1/review-browser/sign-out"),
        ("POST", "/v1/review-browser/apply/verification"),
    }
)
# The declared transport exceptions of Review in a browser, and why.
TRANSPORT_EXCEPTIONS: Final[Mapping[str, str]] = {
    "claude_app.extension": (
        "BeatNeat.mcpb names a program on this computer and a person installs it in the Claude "
        "app, so only that person saves it: in the desktop's Settings or with beatneat "
        "automation claude-extension. Calling clients reach the same playback operations "
        "directly."
    ),
    "server.local_control": (
        "The status icon, sign-in and local status, start, stop and restart commands require "
        "the signed-in account and a verified process on this computer. The icon also works "
        "before HTTP starts. Its Health window reads local disk and backup receipts and "
        "can check the saved music folders only on request from that same desktop. "
        "Only that desktop can view local diagnostic summaries, open the log folder "
        "or preview and save a report for help. "
        "Remote clients use system.status, system.activity, system.drain and "
        "system.drain.cancel. They cannot launch a program in a desktop session."
    ),
    "review_browser.launch": (
        "native-only launch broker: the desktop and beatneat automation review-browser open "
        "ask the API server for a one-time, 60-second code bound to one Review origin; it "
        "refuses browser requests (Origin, Cookie, Fetch Metadata) and the playback token"
    ),
    "review_browser.exchange": (
        "browser-only cookie exchange on Review's own listener: the code and a bootstrap "
        "nonce become an HttpOnly, SameSite=Strict session cookie and a per-tab proof"
    ),
    "review_browser.apply": (
        "browser Review's exact Apply handshake requires a native desktop launch, tab proof "
        "and the configured local verification. The shared review.apply and operation-run "
        "contracts remain available through HTTP, MCP and CLI."
    ),
    "review_browser.events": (
        "browser-only update stream on Review's own listener: revision hints for the open tab, "
        "never data; calling clients read review.queue.page and operations.runs.list"
    ),
    "review_browser.sessions": (
        "the server's in-memory browser sessions: GET /v1/review-browser/status and POST "
        "/v1/review-browser/sign-out (beatneat automation review-browser status|sign-out)"
    ),
}

# Routes that run no catalog operation (liveness, readiness, the catalog, the generic route).
NON_OPERATION_ROUTES: Final = frozenset(
    {
        ("GET", "/health"),
        ("GET", "/v1/status/busy"),
        # Private, lease-bound admission and lookup for a desktop-generated request ID.
        # The operations it starts each retain their public HTTP, MCP and CLI contracts.
        ("POST", "/v1/desktop/review/requests/{request_id}"),
        ("GET", "/v1/desktop/review/requests/{request_id}"),
        ("POST", "/v1/operations/{operation}"),
        # This retired route responds with migration guidance and runs no operation.
        ("POST", "/v1/analytics/genres/played-by-year"),
        *BROWSER_REVIEW_ROUTES,
    }
)

# Operations reachable only through MCP operation_call, POST /v1/operations/{operation} and
# automation call, and why (declared, never omitted silently; see docs/automation.md).
_HOST_MAINTENANCE = (
    "host maintenance an operator runs on the server's own folders (the cache, transaction "
    "backups and interrupted-stage copies, database backup, restore, retention, compression and "
    "compaction, an SMB probe); "
    "each call names its operation explicitly and keeps its preview and confirmation"
)
GENERIC_ONLY_OPERATIONS: Final[Mapping[str, tuple[frozenset[str], str]]] = {
    "artwork.discover_many": (
        frozenset({"mcp", "http"}),
        "a batch of artwork.discover calls (one per file, artwork_discover / POST "
        "/v1/artwork/discover); the generic call takes the batch as one items list",
    ),
    "library.export": (
        frozenset({"mcp"}),
        "writes a report file to a path on the server host; MCP clients name that path in an "
        "explicit operation_call (HTTP: POST /v1/library/export)",
    ),
    "library.saved_views.export": (
        frozenset({"mcp"}),
        "queues a new CSV on the server host. MCP clients name the path in an explicit "
        "operation_call (HTTP POST /v1/library/saved-views/export)",
    ),
    "library.jobs.list": (
        frozenset({"mcp"}),
        "legacy scan-job history; library_scan reports its own job (HTTP: GET /v1/library/jobs)",
    ),
    "library.jobs.resume": (
        frozenset({"mcp"}),
        "resumes an interrupted scan job by id; library_scan rescans the same roots (HTTP: POST "
        "/v1/library/jobs/{job_id}/resume)",
    ),
    "maintenance.backups.clear": (frozenset({"http"}), _HOST_MAINTENANCE),
    "maintenance.backups.preview": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.backups.preview_clear": (frozenset({"http"}), _HOST_MAINTENANCE),
    "maintenance.backups.prune": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.backups.status": (frozenset({"http"}), _HOST_MAINTENANCE),
    # 0.8.37 (part LA): the interrupted-stage copies.
    "maintenance.interrupted_stage.preview": (frozenset({"http"}), _HOST_MAINTENANCE),
    "maintenance.interrupted_stage.clear": (frozenset({"http"}), _HOST_MAINTENANCE),
    "maintenance.cache.preview_prune": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.cache.prune": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.cache.status": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.activity.record": (
        frozenset({"mcp", "http"}),
        "a desktop reporting hook that appends a maintenance outcome to the writer's Activity "
        "and grants no execution or recovery authority",
    ),
    "maintenance.database.backup": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.database.preview_restore": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.database.restore": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    # 0.7.78 (part B): database retention.
    "maintenance.database.compact": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.database.preview_prune": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.database.prune": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    # 0.8.x (unreleased; part Z): lossless compression of the stored documents.
    "maintenance.database.compress.preview": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.database.compress.execute": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "maintenance.smb_check": (frozenset({"mcp", "http"}), _HOST_MAINTENANCE),
    "settings.log_preview": (
        frozenset({"mcp", "http"}),
        "reads only fixed summaries from the host log folder through the generic call",
    ),
    "settings.ai_apps.update": (
        frozenset({"mcp", "http"}),
        "BeatNeat's own Settings window stores the owner's choice through the server; a connected "
        "AI app can't change what it may do itself",
    ),
    "settings.profile.apply_import": (
        frozenset({"mcp", "http"}),
        "portable profiles are files on the server host; settings_get / settings_update (GET "
        "and PATCH /v1/settings) change settings directly",
    ),
    "settings.profile.export": (
        frozenset({"mcp", "http"}),
        "portable profiles are files on the server host; settings_get (GET /v1/settings) reads "
        "every setting",
    ),
    "settings.profile.preview_import": (
        frozenset({"mcp", "http"}),
        "portable profiles are files on the server host; the preview and its confirmation stay "
        "explicit operation calls",
    ),
    "system.update_check": (
        frozenset({"mcp", "http"}),
        "an operator's explicit network check for an attested release; the terminal has "
        "beatneat update-check",
    ),
    # 0.7.95: the SQLite release check is an explicit network call too.
    "system.sqlite_update_check": (
        frozenset({"mcp", "http"}),
        "an operator's explicit network check of SQLite's releases that may install the bundled "
        "SQLite for the next start; the terminal has beatneat update-check --sqlite",
    ),
}


def route_operation(method: str, route: str, catalog: Iterable[str]) -> str | None:
    """The catalog operation a dedicated route runs, ``None`` for a non-operation route."""

    key = (method.upper(), route)
    if key in NON_OPERATION_ROUTES:
        return None
    if key in ROUTE_OPERATIONS:
        return ROUTE_OPERATIONS[key]
    dotted = route.removeprefix("/v1/").replace("/", ".").replace("-", "_")
    names = catalog if isinstance(catalog, set | frozenset) else set(catalog)
    return dotted if dotted in names else None


def tool_operation(tool: str, catalog: Iterable[str]) -> str | None:
    """The catalog operation a typed MCP tool runs (dots as underscores, or the same words in
    another order: ``library_list_roots`` for ``library.roots.list``), else ``None``."""

    if tool in TOOL_OPERATIONS:
        return TOOL_OPERATIONS[tool]
    names = list(catalog)
    for name in names:
        if name.replace(".", "_") == tool:
            return name
    words = frozenset(tool.split("_"))
    matches = [name for name in names if frozenset(name.replace(".", "_").split("_")) == words]
    return matches[0] if len(matches) == 1 else None


def transport_exceptions() -> list[dict[str, str]]:
    """The declared transport exceptions (``system.capabilities``, 0.8.62)."""

    return [
        {"name": name, "reason": reason} for name, reason in sorted(TRANSPORT_EXCEPTIONS.items())
    ]


def generic_only_operations() -> list[dict[str, object]]:
    """The declared generic-only operations (``system.capabilities``)."""

    return [
        {"name": name, "missing": sorted(surfaces), "reason": reason}
        for name, (surfaces, reason) in sorted(GENERIC_ONLY_OPERATIONS.items())
    ]


def _catalog() -> list[str]:
    from .service import _CAPABILITIES

    return [item.name for item in _CAPABILITIES]


def http_routes_by_operation() -> dict[str, list[str]]:
    """``METHOD /path`` of every dedicated route per operation (builds the app, no service)."""

    from types import SimpleNamespace

    from fastapi.routing import APIRoute

    from .api import create_api_app

    catalog = set(_catalog())
    app = create_api_app(SimpleNamespace(), api_token="interface-map")  # type: ignore[arg-type]  # nosec B106 # a placeholder; this app only lists its routes
    routes: dict[str, list[str]] = {}
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        for method in sorted(route.methods or ()):
            operation = route_operation(method, route.path, catalog)
            if operation is not None:
                routes.setdefault(operation, []).append(f"{method} {route.path}")
    return routes


def mcp_tools(service: Any | None = None) -> dict[str, Any]:
    """The typed MCP tools by name (a server over ``service``, or a stand-in)."""

    from types import SimpleNamespace

    from .mcp_server import create_mcp_server

    stand_in: Any = service if service is not None else SimpleNamespace()
    server = create_mcp_server(stand_in)
    return {tool.name: tool for tool in server._tool_manager.list_tools()}


def mcp_tools_by_operation(service: Any | None = None) -> dict[str, list[str]]:
    catalog = _catalog()
    tools: dict[str, list[str]] = {}
    for name in mcp_tools(service):
        operation = tool_operation(name, catalog)
        if operation is not None:
            tools.setdefault(operation, []).append(name)
    return tools
