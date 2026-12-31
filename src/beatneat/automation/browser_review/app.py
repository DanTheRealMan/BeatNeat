"""The pages, assets and JSON routes of Review in a browser (0.8.62, T0913).

Every route sits under ``/review`` behind :class:`~.guard.ReviewGuard`. Pages are a small
server-rendered shell (fixed, context-escaped substitutions only) and a first-party script that
fetches bounded JSON; no build step, CDN, provider, analytics or font request. Library text is
only ever sent as JSON values the page renders as text.

* ``GET /review``: the shell, with a bootstrap nonce for the sign-in exchange.
* ``GET /review/assets/<name>``: the explicit list of packaged files (content-hashed names).
* ``POST /review/session/exchange`` (code and nonce), ``POST /review/session/sign-out``.
* ``GET /review/api/...`` (private reads) and ``POST /review/api/...`` (decisions, bulk
  decisions, job controls): each needs the session cookie and the proof header, and each POST
  the exact Origin and a bounded JSON body (the guard checks those first).

Browser Apply is off by default. Its desktop-bound launch, verification and exact confirmation
run through the same guard, and admission delegates to the shared operation-run manager.

Hardening (0.8.62, T0976):

* **Authority follows the server's state.** Each settings read (at most once a second) also
  reads the saved authorization revision and, at most every ``CREDENTIAL_SECONDS``, the
  configured API token's generation; every launch, sign-in and write reads all three at once,
  in one read serialized with the polls (``refresh``). A change of either ends every browser
  session (``sessions``). An open update feed reads them every second too, so its page learns
  at once.
* **A changed token needs a restart to sign in again.** The native broker still holds the
  token the server started with, so it mints no launch for a changed one
  (``TOKEN_CHANGED_MESSAGE``; ``restart_needed`` in the status) until the server restarts.
* **Writes are admitted when the single writer takes them.** A decision or job control that
  waited behind another write is checked again (session, permission, revision, credential)
  before it starts; one that has started finishes as before.
* **A refusal never expires the cookie.** One browser profile shares the cookie among its tabs:
  an older tab's refused request must not sign out the tab that holds the newer session. Only
  Sign out expires it; a dead cookie grants nothing and lapses with its session.
* **Jobs** have the shared Pause, Continue and Cancel (``stop`` is still accepted as a
  deprecated alias of Pause), and a control's answer carries the shared ``outcome`` and
  ``message``. A browser Apply has the shared Pause and Cancel whenever its run offers them; it
  continues only in its own session under its original consent (0.8.62 integration).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import io
import json
import logging
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from string import Template
from typing import Any, Final

import anyio
import anyio.to_thread
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeout
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from beatneat import __version__
from beatneat.application.review_facets import GROUPS
from beatneat.application.review_preconditions import (
    REVIEW_CHANGED_MESSAGE,
    ReviewChanged,
    current_precondition,
    precondition_of,
    valid_precondition,
)
from beatneat.application.review_queue_paths import review_item_proposed_relative_path
from beatneat.application.review_rows import (
    filename_artist_alias_guidance,
    filename_disagreement_guidance,
    review_field_pairs,
    review_item_has_date_change,
    review_item_requires_identity_recheck,
)
from beatneat.application.review_warnings import approval_warnings
from beatneat.application.run_names import run_kind
from beatneat.automation.approval_batch import ApprovalBatchPreview, ApprovalBatchRecord
from beatneat.automation.lanes import LaneUnavailableError
from beatneat.automation.runs import BROWSER_APPLY, OUTCOME_MESSAGES
from beatneat.automation.writer_readiness import PreviewWriterIdentity, WriterReadiness
from beatneat.config import UserSettings
from beatneat.db import sqlite_library
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.review_dates import (
    LEGACY_YEAR_REAPPROVAL,
    default_review_date_choice,
    review_date_confirmation,
)
from beatneat.domain.source_damage import OUTDATED_GUIDANCE, OUTDATED_LABEL

from .apply_authority import ApplyAuthority, ApplyRefused
from .apply_flow import BrowserApply
from .guard import BUSY_MESSAGE, MAX_BODY_BYTES, ReviewGuard, request_address
from .listener import BoundListener, ListenerAddress
from .projection import (
    PAGE_SIZE,
    CachedSettings,
    QueueQuery,
    RefCodec,
    ReviewReadModel,
    StaleReference,
    comparison_field,
    public_rows,
)
from .reads import CURRENT, QUEUE_SECONDS, SLOW_SECONDS, ReadsBusy, RequestTiming, timed_call
from .sessions import (
    APPLY,
    DECIDE,
    JOBS,
    VIEW,
    BrowserSession,
    BrowserSessionStore,
    SessionRefused,
    permissions_for,
    session_limits,
)

_LOG: Final = logging.getLogger("beatneat.browser_review")
COOKIE_NAME: Final = "mp3c_review"
PROOF_HEADER: Final = "x-review-proof"
BACKGROUND_HEADER: Final = "x-review-background"
# The desktop's own words for Keep as is (``ui/review_approvals_controller``).
KEEP_REASON: Final = "User chose to keep this recording unresolved; current tags retained."
BULK_LIMIT: Final = 50
BULK_SECONDS: Final = 300.0
THUMBNAIL_SIDE: Final = 160
THUMBNAIL_SOURCE_LIMIT: Final = 16 * 1024 * 1024
THUMBNAIL_CACHE: Final = 256
EVENT_SECONDS: Final = 1.0
FEED_SECONDS: Final = 600.0
JOB_LIMIT: Final = 20
# How often the configured API token is read again while requests arrive (a credential store
# read); every launch, sign-in and write reads it at once.
CREDENTIAL_SECONDS: Final = 2.0
# The native broker's refusal after the configured API token changed while the server runs: it
# still holds the token it started with, so new launches wait for a restart.
TOKEN_CHANGED_MESSAGE: Final = (
    "The API token changed while the background server runs, so every browser session ended. "
    "Restart the background server to use the new token, then open Review in a browser again."
)
JOB_ACTIONS: Final = ("pause", "continue", "cancel")
# The browser's earlier word for its stop that keeps progress, accepted as Pause (deprecated).
DEPRECATED_JOB_ACTIONS: Final = {"stop": "pause"}
KEEP_FIELDS: Final = (
    "title",
    "artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "filename",
    "album_artist",
    "track",
    "disc",
)
_ASSET_PACKAGE: Final = "beatneat.assets"
# The packaged files the pages may load: published name stem -> (package folder, file, type).
_ASSETS: Final[dict[str, tuple[str, str, str]]] = {
    "review.css": ("browser_review", "review.css", "text/css; charset=utf-8"),
    "review.js": ("browser_review", "review.js", "text/javascript; charset=utf-8"),
    "icon.svg": ("", "beatneat-icon-small.svg", "image/svg+xml"),
    "IBMPlexSans.ttf": ("fonts", "IBMPlexSans[wdth,wght].ttf", "font/ttf"),
    "IBMPlexMono-Regular.ttf": ("fonts", "IBMPlexMono-Regular.ttf", "font/ttf"),
    "Barlow-SemiBold.ttf": ("fonts", "Barlow-SemiBold.ttf", "font/ttf"),
    "Barlow-OFL.txt": ("fonts", "Barlow-OFL.txt", "text/plain; charset=utf-8"),
    "IBMPlexSans-OFL.txt": ("fonts", "IBMPlexSans-OFL.txt", "text/plain; charset=utf-8"),
    "IBMPlexMono-OFL.txt": ("fonts", "IBMPlexMono-OFL.txt", "text/plain; charset=utf-8"),
}


class Refusal(Exception):
    """A plain-language refusal for the page: status, code, message and what to do next."""

    def __init__(self, status: int, code: str, message: str, action: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.action = action


def _read_asset(folder: str, name: str) -> bytes:
    base = resources.files(_ASSET_PACKAGE)
    target = base.joinpath(folder, name) if folder else base.joinpath(name)
    return target.read_bytes()


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    data: bytes
    content_type: str


def packaged_assets() -> dict[str, Asset]:
    """The assets by their content-hashed published names (``review.3f2a9c1d.css``)."""

    found: dict[str, Asset] = {}
    for stem, (folder, name, content_type) in _ASSETS.items():
        if stem == "review.css":
            continue
        data = _read_asset(folder, name)
        found[stem] = _hashed(stem, data, content_type)
    # The style sheet names the fonts by their hashed names, so it is hashed after them.
    folder, name, content_type = _ASSETS["review.css"]
    css = _read_asset(folder, name).decode("utf-8")
    for stem, asset in found.items():
        css = css.replace("{{asset:" + stem + "}}", asset.name)
    found["review.css"] = _hashed("review.css", css.encode("utf-8"), content_type)
    return found


def _hashed(stem: str, data: bytes, content_type: str) -> Asset:
    digest = hashlib.sha256(data).hexdigest()[:10]
    base, _dot, suffix = stem.rpartition(".")
    return Asset(f"{base}.{digest}.{suffix}", data, content_type)


@dataclass(slots=True)
class _Bulk:
    session: BrowserSession
    action: str
    selections: list[dict[str, Any]]
    refs: list[str]
    confirmation_id: str | None
    expires_at: float
    # 0.8.65 verification: every selected row changes nothing: Approve confirms them as they are.
    as_is: bool = False


class BrowserReviewRuntime:
    """Review in a browser inside one automation API server (see the package)."""

    def __init__(
        self,
        service: Any,
        *,
        generation: str,
        bound: BoundListener,
        clock: Callable[[], float] = time.monotonic,
        model: ReviewReadModel | None = None,
        credential: Callable[[], str | None] | None = None,
        authorization: Callable[[], int | None] | None = None,
    ) -> None:
        """``generation`` is the started credential's, the one the API server's native broker
        accepts; ``credential`` answers the configured one's now (None: not known now) and
        ``authorization`` the saved authorization revision (by default read from
        ``service``'s database). Neither is ever a credential value."""

        self.service = service
        self.bound = bound
        self.clock = clock
        self._lock = threading.Lock()
        self._accepted_generation = generation
        self._credential = credential
        self._credential_read_at = float("-inf")
        self._authorization = authorization or _saved_authorization(service)
        self.store = BrowserSessionStore(generation=generation, clock=clock)
        self.settings = CachedSettings(self._read_settings)
        if model is None:
            factory = getattr(service, "review_read_model", None)
            model = (
                factory(settings=self.settings)
                if callable(factory)
                else _standalone_model(service, self.settings)
            )
        self.model = model
        self.refs: RefCodec = model.refs
        self.apply = BrowserApply(service, model, current=self.apply_authority, clock=clock)
        self.assets = packaged_assets()
        # Reads, writes and covers each have a bounded number of workers; the threads come from
        # one pool of their own, never the server's default one the API's requests use.
        self.read_limiter = anyio.CapacityLimiter(4)
        self.write_limiter = anyio.CapacityLimiter(1)
        self.cover_limiter = anyio.CapacityLimiter(2)
        self.thread_limiter = anyio.CapacityLimiter(8)
        self.apply_preview_limiter = anyio.CapacityLimiter(1)
        self._bulk: OrderedDict[str, _Bulk] = OrderedDict()
        self._thumbnails: OrderedDict[tuple[int, int, int], bytes | None] = OrderedDict()
        self._tickets: dict[str, int] = {}
        self._changes = 0
        self.store.on_revocation(self._changed)
        self.store.on_revocation(self.apply.store.discard_ended)

    # -- authority ------------------------------------------------------------------------------

    def _read_settings(self) -> Any:
        """A cached read's settings (a poll): the credential at most every
        ``CREDENTIAL_SECONDS``."""

        return self._read_authority(force=False)

    def _read_authority(self, *, force: bool, for_apply: bool = False) -> Any:
        """The service's settings; with them the saved authorization revision and the
        configured credential's generation, which end every session when they change.
        ``force`` reads the credential whatever the poll interval."""

        settings = self.service._settings()
        mode = str(getattr(settings, "browser_review_mode", "off"))
        # A command-line or environment credential is fixed for the server's life.
        generation = (
            self._accepted_generation
            if for_apply and self._credential is None
            else self._configured_generation(force=force)
        )
        authorization = self._authorization()
        ended = self.store.observe(generation=generation, authorization=authorization, mode=mode)
        if ended == "revoked":
            # Said where the operator looks (no value): new launches wait for a restart.
            _LOG.warning(
                "browser review sessions ended: %s",
                TOKEN_CHANGED_MESSAGE,
                extra={"reason": "credential_changed"},
            )
        elif ended is not None:
            _LOG.info("browser review sessions ended", extra={"reason": "settings_changed"})
        if for_apply and (
            authorization is None or generation is None or generation != self._accepted_generation
        ):
            raise ApplyRefused("BeatNeat could not verify the current browser sign-in.")
        return settings

    def _configured_generation(self, *, force: bool = False) -> str | None:
        if self._credential is None:
            return None
        now = time.monotonic()
        with self._lock:
            if not force and now - self._credential_read_at < CREDENTIAL_SECONDS:
                return None
            self._credential_read_at = now
        return self._credential()

    def refresh(self, *, for_apply: bool = False) -> Any:
        """The settings, the revision and the credential read now (a launch, a sign-in, a
        write's admission).

        It is one read under the settings cache's own lock, so a poll under way finishes
        first and cannot take this read's place; the credential is read here whatever the
        poll interval. A credential store that cannot be read keeps the last generation known.
        """

        return self.settings.reload(lambda: self._read_authority(force=True, for_apply=for_apply))

    def restart_needed(self) -> bool:
        """Whether the configured API token is no longer the one the native broker accepts:
        no launch is minted until the automation server restarts."""

        return self.store.generation != self._accepted_generation

    def admit(self, session: BrowserSession, permission: str) -> Any:
        """Refuse a queued write whose authority ended while it waited (on its worker thread,
        when the single writer has taken it and before the operation starts)."""

        settings = self.refresh(for_apply=permission == APPLY)
        lifetime, idle = session_limits(settings)
        try:
            self.store.recheck(
                session,
                lifetime_seconds=lifetime,
                idle_seconds=idle,
                mode=str(getattr(settings, "browser_review_mode", "off")),
            )
        except SessionRefused as refused:
            raise Refusal(401, refused.reason, refused.message, "sign_in") from None
        if not session.allows(permission, permissions_for(settings)):
            raise _not_allowed()
        return settings

    def apply_authority(self, session: BrowserSession) -> tuple[UserSettings, ApplyAuthority]:
        settings = self.admit(session, APPLY)
        verification = settings.browser_review_apply_verification
        writer = self._apply_writer()
        revision = session.authorization
        if writer is None or revision is None or verification == "disabled":
            raise ApplyRefused("Apply files in the desktop until the background server can write.")
        return settings, ApplyAuthority(
            writer,
            revision,
            verification,
            settings.browser_review_apply_preview_minutes * 60,
            settings.browser_review_apply_verified_minutes * 60,
        )

    def _apply_writer(self) -> PreviewWriterIdentity | None:
        readiness = getattr(self.service, "writer_readiness", None)
        return (
            readiness.preview_writer_identity() if isinstance(readiness, WriterReadiness) else None
        )

    def apply_challenge(
        self, proof: str, *, challenge: str | None = None, approved: bool = False
    ) -> dict[str, Any] | None:
        try:
            return self.apply.desktop_challenge(proof, challenge=challenge, approved=approved)
        except Refusal:
            raise ApplyRefused("This verification is no longer open.") from None

    # -- the native launch broker ---------------------------------------------------------------

    def mode(self) -> str:
        return str(getattr(self.settings(), "browser_review_mode", "off"))

    def launch(
        self, family: str = "ipv4", *, desktop_apply: bool = False, hello_available: bool = True
    ) -> dict[str, Any]:
        """A one-time launch for this server's Review origin (the native broker's answer)."""

        settings = self.refresh()
        if desktop_apply and APPLY in permissions_for(settings):
            try:
                settings = self.refresh(for_apply=True)
            except ApplyRefused:
                desktop_apply = False
                settings = self.refresh()
        mode = str(getattr(settings, "browser_review_mode", "off"))
        if mode == "off":
            raise ValueError("Review in a browser is off. Turn it on in Settings first.")
        address = self.bound.address_of(family)
        if address is None:
            raise ValueError("Review in a browser has no IPv6 address on this computer.")
        permissions = permissions_for(settings)
        proof = None
        if (
            desktop_apply
            and APPLY in permissions
            and self._apply_writer() is not None
            and (settings.browser_review_apply_verification != "hello" or hello_available)
        ):
            proof = secrets.token_urlsafe(32)
        else:
            permissions = permissions - {APPLY}
        try:
            # Only for the credential the broker holds: after a change, a restart first.
            code = self.store.mint_launch(
                address.origin,
                permissions,
                mode=mode,
                generation=self._accepted_generation,
                native_apply=proof,
            )
        except SessionRefused:
            raise ValueError(TOKEN_CHANGED_MESSAGE) from None
        _LOG.info(
            "browser review launch minted",
            extra={"origin_family": address.family, "permissions": sorted(permissions)},
        )
        return {
            "url": f"{address.origin}/review#launch={code}",
            "origin": address.origin,
            "expires_in_seconds": 60,
            "permissions": sorted(permissions),
            "mode": mode,
            **({"desktop_review": proof} if proof is not None else {}),
        }

    def status(self) -> dict[str, Any]:
        """Non-secret enabled and ready state (no credential, session or path)."""

        mode = self.mode()
        return {
            "enabled": mode != "off",
            "mode": mode,
            "ready": True,
            "origins": [address.origin for address in self.bound.addresses],
            "notes": list(self.bound.notes),
            **self.store.summary(),
            "queue_index": self.model.index_state(),
            "apply_in_browser": (
                APPLY in permissions_for(self.settings()) and self._apply_writer() is not None
            ),
            # The API token changed while the server runs: launches wait for a restart.
            "restart_needed": self.restart_needed(),
        }

    def start_warming(self) -> threading.Thread:
        """Warm the read model on a background thread: the first page's needs, then the
        filters' index (built on its own thread) and what the first decision reads (the
        automation server calls it as Review starts listening)."""

        def warm() -> None:
            with contextlib.suppress(Exception):
                self.model.warm()
            self.model.ensure_index()
            self.warm_decisions()
            with contextlib.suppress(Exception):
                self.warm_lists()

        thread = threading.Thread(target=warm, name="browser-review-warm", daemon=True)
        thread.start()
        return thread

    def warm_decisions(self) -> None:
        """The Library's spellings an approval converges to, read before the first one."""

        spellings = getattr(self.service, "warm_approval_spellings", None)
        if spellings is not None:
            with contextlib.suppress(Exception):
                spellings()

    def warm_lists(self) -> None:
        """0.8.65: the automation interfaces' first list (``service.warm_review_lists``)."""

        warm = getattr(self.service, "warm_review_lists", None)
        if warm is not None:
            warm(self.model.request_is_new)

    def listener_document(self) -> dict[str, Any]:
        """The listener's origins and counts, without a settings or database read."""

        return {
            "listening": True,
            "origins": [address.origin for address in self.bound.addresses],
            **self.store.summary(),
        }

    def sign_out_all(self) -> dict[str, Any]:
        return {"signed_out": self.store.revoke_all("revoked")}

    def _changed(self) -> None:
        with self._lock:
            self._changes += 1

    # -- sessions -------------------------------------------------------------------------------

    def address(self, request: Request) -> ListenerAddress:
        address = request_address(request.scope, self.bound)
        if address is None:  # the guard refused it already
            raise Refusal(421, "wrong_address", "This address does not serve Review.")
        return address

    async def require(
        self, request: Request, permission: str = VIEW, *, activity: bool = True
    ) -> BrowserSession:
        address = self.address(request)
        try:
            with anyio.fail_after(QUEUE_SECONDS):
                settings = await anyio.to_thread.run_sync(self.settings, limiter=self.read_limiter)
        except TimeoutError:
            raise ReadsBusy from None
        mode = str(getattr(settings, "browser_review_mode", "off"))
        lifetime, idle = session_limits(settings)
        background = request.headers.get(BACKGROUND_HEADER) == "1"
        try:
            session = self.store.authenticate(
                request.cookies.get(COOKIE_NAME),
                request.headers.get(PROOF_HEADER),
                address.origin,
                activity=activity and not background,
                lifetime_seconds=lifetime,
                idle_seconds=idle,
                mode=mode,
            )
        except SessionRefused as refused:
            raise Refusal(401, refused.reason, refused.message, "sign_in") from None
        if not session.allows(permission, permissions_for(settings)):
            raise _not_allowed()
        return session

    def ticket(self, session: BrowserSession, kind: str) -> Callable[[], bool]:
        """A superseded-request check: a newer request of ``kind`` replaces this one."""

        key = f"{session.session_id}:{kind}"
        with self._lock:
            number = self._tickets.get(key, 0) + 1
            self._tickets[key] = number

        def current() -> bool:
            with self._lock:
                return self._tickets.get(key) == number

        return current

    # -- reads ----------------------------------------------------------------------------------

    def skipped_ids(self, session: BrowserSession) -> list[int]:
        found = []
        for ref in session.skipped:
            with contextlib.suppress(StaleReference):
                found.append(self.refs.row_id(ref))
        return found

    def queue(
        self, session: BrowserSession, query: QueueQuery, cursor: str | None, limit: int
    ) -> dict[str, Any]:
        result = self.model.page(
            query, cursor=cursor, limit=limit, skipped=self.skipped_ids(session)
        )
        rows = public_rows(result.rows)
        for row, source in zip(rows, result.rows, strict=True):
            row["skipped"] = bool(
                row["ref"] in session.skipped
                and row.get("decidable")
                and not source.get("_apply_undone")
            )
        return {
            "rows": rows,
            "cursor": result.cursor,
            "revision": result.revision,
            "source": result.source,
            "loading": result.loading,
            "revision_changed": result.revision_changed,
            "query": query.document(),
        }

    def detail(self, session: BrowserSession, ref: str) -> dict[str, Any]:
        record_id = self.refs.row_id(ref)
        item = self.model.item(record_id)
        if item is None:
            raise Refusal(
                404,
                "not_listed",
                "This proposal is no longer in Review. Refresh the queue.",
                "refresh",
            )
        row = self.model.row_document(item)
        settings = self.settings()
        display = self.model.display()
        rename = review_item_proposed_relative_path(
            item,
            settings=settings,
            available_roots=self.model.roots(),
            session_factory=self.model.reads,
        )
        fields = [
            comparison_field(name, current, proposed or "")
            for name, current, proposed in review_field_pairs(item)
        ]
        album_artist_keeps: dict[str, dict[str, Any]] = {}
        if item.top_candidate_id and session.allows(DECIDE, permissions_for(settings)):
            with self.model.reads() as read:
                choices = IdentificationReviewRepository(
                    read, settings=settings
                ).preview_album_artist_keeps(Path(item.path), item.top_candidate_id)
            album_artist_keeps = {
                choice: comparison_field("album_artist", item.current_album_artist, value or "")
                for choice, value in choices.items()
            }
            if choices:
                album_artist_keeps["album_artist"] = comparison_field(
                    "album_artist", item.current_album_artist, item.current_album_artist
                )
        if item.date_choices and "date" not in item.field_policy_kept:
            date_field = next(field for field in fields if field["name"] == "date")
            date_field["keep_checked"] = default_review_date_choice() == "file"
            date_field["date_proposed"] = item.proposed_date
            if len(item.date_choices) > 2:
                date_field["choices"] = item.date_choices[1:]
        warnings = [
            text
            for text in (
                # 0.8.64: the desktop's words for a saved audio check from an older version.
                OUTDATED_LABEL if item.integrity_outdated else None,
                OUTDATED_GUIDANCE if item.integrity_outdated else None,
                item.damage_summary if item.damaged_source else None,
                item.duration_phrase,
                item.spelling_phrase,
                item.unreadable_phrase,
                item.field_policy_hold,
                LEGACY_YEAR_REAPPROVAL if item.needs_date_reapproval else None,
                filename_artist_alias_guidance(item),
                filename_disagreement_guidance(item, file_name=display.name(item.path))
                if review_item_requires_identity_recheck(item)
                else None,
            )
            if text
        ]
        return {
            **{key: value for key, value in row.items() if not key.startswith("_")},
            "file": display.name(item.path),
            "fields": fields,
            "album_artist_keeps": album_artist_keeps,
            "album_artist_policy_keeps": [
                field for field in item.field_policy_kept if field in ("album", "artist")
            ],
            "provider": item.provider,
            "reason": item.reason or "",
            "warnings": warnings,
            "needs_date_reapproval": item.needs_date_reapproval,
            "file_name": None if rename is None else comparison_field("filename", *rename),
            "cover": {
                "count": int(item.current_artwork_count or 0),
                "thumbnail": bool(
                    getattr(settings, "browser_review_cover_thumbnails", True)
                    and (item.current_artwork_count or 0) > 0
                ),
                "status": (
                    "The file has a cover."
                    if (item.current_artwork_count or 0) > 0
                    else "The file has no cover yet."
                ),
            },
            "skipped": ref in session.skipped and not item.apply_undone,
            "desktop_only": (
                "Apply, value editing, album decisions and covers are in BeatNeat's desktop Review."
            ),
        }

    def why(self, ref: str) -> dict[str, Any]:
        record_id = self.refs.row_id(ref)
        item = self.model.item(record_id)
        if item is None:
            raise Refusal(404, "not_listed", "This proposal is no longer in Review.", "refresh")
        document = self.service.get_review_why(candidate_id=item.top_candidate_id)
        why = document.get("why") if isinstance(document, Mapping) else None
        return {"why": _why_view(why if isinstance(why, Mapping) else {})}

    def thumbnail(self, ref: str) -> bytes | None:
        settings = self.settings()
        if not getattr(settings, "browser_review_cover_thumbnails", True):
            return None
        record_id = self.refs.row_id(ref)
        from beatneat.db.models import InventoryRecordModel

        with self.model.reads() as session:
            record = session.get(InventoryRecordModel, record_id)
            if record is None or int(record.artwork_count or 0) <= 0:
                return None
            path = Path(record.path)
            key = (record_id, int(record.size_bytes), int(record.modified_time_ns))
        with self._lock:
            if key in self._thumbnails:
                self._thumbnails.move_to_end(key)
                return self._thumbnails[key]
        image = _cover_thumbnail(path, key[1], key[2])
        with self._lock:
            self._thumbnails[key] = image
            while len(self._thumbnails) > THUMBNAIL_CACHE:
                self._thumbnails.popitem(last=False)
        return image

    # -- decisions ------------------------------------------------------------------------------

    def decide(
        self,
        session: BrowserSession,
        origin: ListenerAddress,
        ref: str,
        action: str,
        precondition: object,
        keep: object,
        date_choice: object = None,
    ) -> dict[str, Any]:
        if action in {"skip", "unskip"}:
            self.refs.row_id(ref)
            (session.skip if action == "skip" else session.unskip)([ref])
            return {"result": "skipped" if action == "skip" else "unskipped", "ref": ref}
        if action not in {"approve", "keep", "undo"}:
            raise Refusal(400, "action", "Choose Approve, Keep as is, Skip or Undo decision.")
        expected = valid_precondition(precondition)
        if expected is None:
            raise Refusal(400, "precondition", "Read the proposal before deciding.", "refresh")
        record_id = self.refs.row_id(ref)
        item = self.model.item(record_id)
        if item is None:
            raise Refusal(409, "review_changed", REVIEW_CHANGED_MESSAGE, "refresh")
        path = Path(item.path)
        operation = {
            "approve": "review.approve",
            "keep": "review.reject",
            "undo": "review.unapprove",
        }
        if action == "approve" and date_choice is not None and not isinstance(date_choice, str):
            raise Refusal(400, "date_choice", "Choose a date offered in Review.")
        locks = _locks(keep) if action == "approve" else {}
        # 0.8.65 verification: a proposal that changes nothing, or whose every change is kept,
        # is approved as it is through the writer (the row leaves Review as Up to date).
        as_is = action == "approve" and self._changes_nothing(
            item, [name.removeprefix("lock_") for name in locks]
        )
        name = "review.approve_as_is" if as_is else operation[action]
        outcome = "refused"
        try:
            with self.service.activity.track(name, transport="http", arguments={"path": str(path)}):
                if as_is:
                    with self.model.reads() as db:
                        if current_precondition(db, path) != expected:
                            raise ReviewChanged()
                    self.service.approve_as_is([(path, item.top_candidate_id)])
                elif action == "approve":
                    self.service.approve(
                        path,
                        item.top_candidate_id,
                        precondition=expected,
                        date_choice=date_choice,
                        **locks,
                    )
                elif action == "keep":
                    self.service.reject(
                        path, item.top_candidate_id, reason=KEEP_REASON, precondition=expected
                    )
                else:
                    result = self.service.unapprove(path, precondition=expected)
                    if not result.get("withdrawn"):
                        raise ReviewChanged()
            outcome = "recorded"
        finally:
            self._audit(session, origin, action, [item.inventory_record_id], outcome)
        session.unskip([ref])
        self.model.revision.bump()
        fresh = self.model.item(record_id)
        return {
            "result": (
                "approved_as_is"
                if as_is
                else {"approve": "approved", "keep": "kept", "undo": "withdrawn"}[action]
            ),
            "ref": ref,
            "row": None if fresh is None else public_rows([self.model.row_document(fresh)])[0],
        }

    def bulk_preview(self, session: BrowserSession, action: str, refs: object) -> dict[str, Any]:
        if action not in {"approve", "keep", "skip"}:
            raise Refusal(400, "action", "Choose Approve selected, Keep selected as is or Skip.")
        if (
            not isinstance(refs, list)
            or not 1 <= len(refs) <= BULK_LIMIT
            or not all(isinstance(ref, str) for ref in refs)
            or len(set(refs)) != len(refs)
        ):
            raise Refusal(400, "selection", f"Select 1 to {BULK_LIMIT} rows on this page.")
        records = {ref: self.refs.row_id(ref) for ref in refs}
        if action == "skip":
            return self._remember_bulk(session, action, [], list(refs), None, refs)
        found = self.model.rows_for(list(records.values()))
        eligible: list[tuple[str, Any]] = []
        excluded: list[dict[str, str]] = []
        display = self.model.display()
        for ref, record_id in records.items():
            item = found.get(record_id)
            if item is None:
                raise Refusal(409, "review_changed", REVIEW_CHANGED_MESSAGE, "refresh")
            name = display.name(item.path)
            if (
                item.decision_state != ReviewState.REQUIRED.value
                or item.candidate_status != "proposed"
            ):
                excluded.append(
                    {"ref": ref, "file": name, "why": "No longer waits for a decision."}
                )
            elif action.startswith("approve") and (warnings := approval_warnings(item)):
                excluded.append({"ref": ref, "file": name, "why": " ".join(warnings)})
            elif item.damaged_source:
                excluded.append(
                    {"ref": ref, "file": name, "why": "Damaged source: decide it on its own."}
                )
            elif item.field_policy_hold:
                excluded.append({"ref": ref, "file": name, "why": item.field_policy_hold})
            else:
                eligible.append((ref, item))
        if not eligible:
            raise Refusal(
                409,
                "nothing_eligible",
                "None of the selected rows can be decided together. Decide them one at a time.",
            )
        with self.model.reads() as db:
            preconditions = {ref: precondition_of(db, item) for ref, item in eligible}
        selections = [
            {
                "path": item.path,
                "candidate_id": item.top_candidate_id,
                "precondition": preconditions[ref],
            }
            for ref, item in eligible
        ]
        confirmation = None
        # 0.8.65 verification: when no selected row changes anything, Approve confirms them as
        # they are through the writer (``review.approve_as_is``), as the desktop does.
        as_is = action == "approve" and all(
            self._changes_nothing(item, []) for _ref, item in eligible
        )
        if action == "approve" and not as_is:
            preview = self.service.preview_review_approval_batch(
                ApprovalBatchPreview.model_validate(
                    {
                        "selections": [
                            {
                                "path": entry["path"],
                                "candidate_id": entry["candidate_id"],
                                "needs_approval": True,
                            }
                            for entry in selections
                        ]
                    }
                )
            )
            confirmation = str(preview.get("confirmation_id") or "") or None
            if confirmation is None:
                raise Refusal(409, "review_changed", REVIEW_CHANGED_MESSAGE, "refresh")
        preview_rows = [
            {"ref": ref, "file": display.name(item.path), "title": item.proposed_title or ""}
            for ref, item in eligible
        ]
        return self._remember_bulk(
            session,
            action,
            selections,
            [ref for ref, _item in eligible],
            confirmation,
            refs,
            rows=preview_rows,
            excluded=excluded,
            as_is=as_is,
            date_change_count=sum(review_item_has_date_change(item) for _, item in eligible)
            if action == "approve" and not as_is
            else 0,
        )

    def _changes_nothing(self, item: Any, kept: Sequence[str]) -> bool:
        """0.8.65 verification: whether Approve on this row confirms the file as it is: its
        proposal changes no tag the reviewer doesn't keep, and no file name or folder."""

        from beatneat.application.review_facets import BITS, changed_field_bits
        from beatneat.application.review_queue_paths import review_item_path_change_kind

        bits = changed_field_bits(item)
        for key, position in BITS.items():
            field = key.removeprefix("change:")
            if (
                key.startswith("change:")
                and field not in {"path", "cover"}
                and bits & (1 << position)
                and field not in kept
            ):
                return False
        if "filename" in kept:
            return True
        settings = self.service._settings()
        return (
            review_item_path_change_kind(
                item, settings=settings, available_roots=self.model.roots()
            )
            == "none"
        )

    def _remember_bulk(
        self,
        session: BrowserSession,
        action: str,
        selections: list[dict[str, Any]],
        refs: list[str],
        confirmation: str | None,
        asked: list[str],
        *,
        rows: list[dict[str, str]] | None = None,
        excluded: list[dict[str, str]] | None = None,
        as_is: bool = False,
        date_change_count: int = 0,
    ) -> dict[str, Any]:
        token = hashlib.sha256(
            json.dumps([session.session_id, action, refs, time.time_ns()]).encode()
        ).hexdigest()[:32]
        with self._lock:
            now = self.clock()
            for key in [key for key, bulk in self._bulk.items() if bulk.expires_at <= now]:
                del self._bulk[key]
            self._bulk[token] = _Bulk(
                session, action, selections, refs, confirmation, now + BULK_SECONDS, as_is=as_is
            )
            while len(self._bulk) > 32:
                self._bulk.popitem(last=False)
        return {
            "token": token,
            "action": action,
            "count": len(refs),
            "asked": len(asked),
            "rows": rows if rows is not None else [{"ref": ref} for ref in refs],
            "excluded": excluded or [],
            "as_is": as_is,
            "date_change_count": date_change_count,
            "date_choice": default_review_date_choice()
            if action == "approve" and not as_is
            else None,
            "date_summary": review_date_confirmation(date_change_count),
        }

    def bulk_commit(
        self, session: BrowserSession, origin: ListenerAddress, token: object
    ) -> dict[str, Any]:
        with self._lock:
            bulk = self._bulk.pop(token, None) if isinstance(token, str) else None
        if bulk is None or bulk.session is not session or bulk.expires_at <= self.clock():
            raise Refusal(
                409,
                "bulk_expired",
                "This selection's preview expired. Preview it again.",
                "refresh",
            )
        if bulk.action == "skip":
            session.skip(bulk.refs)
            return {"result": "skipped", "count": len(bulk.refs), "refs": bulk.refs}
        records = [self.refs.row_id(ref) for ref in bulk.refs]
        outcome = "refused"
        left_out: list[dict[str, str]] = []
        try:
            if bulk.as_is:
                with self.service.activity.track(
                    "review.approve_as_is",
                    transport="http",
                    arguments={"paths": [entry["path"] for entry in bulk.selections]},
                ):
                    with self.model.reads() as db:
                        for entry in bulk.selections:
                            if (
                                current_precondition(db, Path(entry["path"]))
                                != entry["precondition"]
                            ):
                                raise ReviewChanged()
                    approved = self.service.approve_as_is(
                        [(Path(entry["path"]), entry["candidate_id"]) for entry in bulk.selections]
                    )
                    left_out = list(approved.get("left_out") or [])
            elif bulk.action == "keep":
                operation = "review.reject.batch"
                with self.service.activity.track(
                    operation,
                    transport="http",
                    arguments={"paths": [entry["path"] for entry in bulk.selections]},
                ):
                    self.service.reject_batch(bulk.selections, reason=KEEP_REASON)
            else:
                with self.service.activity.track(
                    "review.approvals.batch.record",
                    transport="http",
                    arguments={"paths": [entry["path"] for entry in bulk.selections]},
                ):
                    with self.model.reads() as db:
                        for entry in bulk.selections:
                            current = current_precondition(db, Path(entry["path"]))
                            if current != entry["precondition"]:
                                raise ReviewChanged()
                    self.service.record_review_approval_batch(
                        ApprovalBatchRecord.model_validate(
                            {
                                "selections": [
                                    {
                                        "path": entry["path"],
                                        "candidate_id": entry["candidate_id"],
                                        "needs_approval": True,
                                    }
                                    for entry in bulk.selections
                                ],
                                "confirmation_id": bulk.confirmation_id,
                            }
                        )
                    )
            outcome = "recorded"
        finally:
            self._audit(session, origin, f"bulk_{bulk.action}", records, outcome)
        session.unskip(bulk.refs)
        self.model.revision.bump()
        answer: dict[str, Any] = {
            "result": "kept" if bulk.action == "keep" else "approved",
            "count": len(bulk.refs) - len(left_out),
            "refs": bulk.refs,
        }
        if bulk.as_is:
            # 0.8.65 verification: Approve as is leaves out and names a row that changes
            # something by then.
            display = self.model.display()
            answer["left_out"] = [
                {"file": display.name(str(item.get("path"))), "why": str(item.get("reason"))}
                for item in left_out
            ]
        return answer

    def _audit(
        self,
        session: BrowserSession,
        origin: ListenerAddress,
        action: str,
        records: list[int],
        outcome: str,
    ) -> None:
        """A decision's audit line: origin, session, targets and result (no credential)."""

        _LOG.info(
            "browser review decision",
            extra={
                "origin": origin.origin,
                "browser_session": session.session_id,
                "action": action,
                "inventory_record_ids": records[:BULK_LIMIT],
                "result": outcome,
            },
        )

    # -- jobs -----------------------------------------------------------------------------------

    def jobs(self, session: BrowserSession) -> dict[str, Any]:
        registry = getattr(self.service, "operation_runs", None)
        if registry is None:
            return {"jobs": [], "available": False}
        settings = self.settings()
        allowed = session.allows(JOBS, permissions_for(settings))
        active = registry.list_runs(status="active", limit=JOB_LIMIT)["runs"]
        recent = registry.list_runs(
            status="completed,failed,cancelled,interrupted", limit=JOB_LIMIT
        )["runs"]
        seen: set[str] = set()
        jobs = []
        for document in [*active, *recent]:
            run_id = str(document.get("run_id"))
            if run_id in seen:
                continue
            visible, resumable, ended = self._apply_job_access(session, document)
            if not visible:
                continue
            seen.add(run_id)
            jobs.append(
                self._job(
                    self._apply_job_result(registry, document),
                    allowed,
                    resumable=resumable,
                    ended=ended,
                )
            )
            if len(jobs) >= JOB_LIMIT:
                break
        return {"jobs": jobs, "available": True, "controls": allowed}

    def job(self, session: BrowserSession, ref: str) -> dict[str, Any]:
        registry = self.service.operation_runs
        run_id = self.refs.run_id(ref)
        document = registry.document(run_id, items_limit=0, include_result=False)
        visible, resumable, ended = self._apply_job_access(session, document)
        if not visible:
            raise Refusal(404, "not_found", "This job is not available in this tab.")
        settings = self.settings()
        return {
            "job": self._job(
                self._apply_job_result(registry, document),
                session.allows(JOBS, permissions_for(settings)),
                resumable=resumable,
                ended=ended,
            )
        }

    @staticmethod
    def _apply_job_result(registry: Any, document: Mapping[str, Any]) -> Mapping[str, Any]:
        if document.get("transport") != BROWSER_APPLY or document.get("status") not in {
            "completed",
            "paused",
            "cancelled",
            "failed",
            # 0.8.61: a run its operation refused before any work shows as refused.
            "refused",
            "interrupted",
        }:
            return document
        return dict(registry.document(document["run_id"], items_limit=0, include_result=True))

    def _apply_job_access(
        self, session: BrowserSession, document: Mapping[str, Any]
    ) -> tuple[bool, bool, bool]:
        """Whether this tab sees the job, may Continue it (a browser Apply under its original
        consent) and whether a shared Cancel already ended that interrupted Apply (0.8.62)."""

        if document.get("transport") != BROWSER_APPLY:
            return True, False, False
        run_id = str(document.get("run_id"))
        owned = self.apply.store.owns_run(session, run_id)
        if document.get("status") != "interrupted":
            return owned, False, False
        try:
            consent = self.apply.read_interrupted(session, run_id)
        except (ApplyRefused, Refusal):
            return owned, False, False
        return (
            owned or consent is not None,
            consent is not None and consent.resumable,
            consent is not None and consent.cancelled,
        )

    def _job(
        self,
        document: Mapping[str, Any],
        allowed: bool,
        *,
        resumable: bool = False,
        ended: bool = False,
    ) -> dict[str, Any]:
        """Show Pause and Cancel whenever the run offers them, including between files.

        An interrupted browser Apply can continue only under its original consent
        (``resumable``), until a shared Cancel ends it (``ended``).
        """

        operation = str(document.get("operation") or "")
        kind = run_kind(operation)
        apply_job = document.get("transport") == BROWSER_APPLY
        progress = document.get("progress") or {}
        controls = document.get("controls") or {}
        status = str(document.get("status") or "")
        needs_confirmation = bool(controls.get("resume_needs")) or (
            document.get("stop_reason") == "gate_failed"
        )
        can_continue = bool(controls.get("resume")) and not needs_confirmation
        percent = progress.get("percent") if isinstance(progress, Mapping) else None
        done = progress.get("done") if isinstance(progress, Mapping) else None
        total = progress.get("total") if isinstance(progress, Mapping) else None
        eta = progress.get("eta_seconds") if isinstance(progress, Mapping) else None
        stage = progress.get("stage") if isinstance(progress, Mapping) else None
        return {
            "ref": self.refs.run(str(document.get("run_id"))),
            "title": "Apply approved tracks" if apply_job else kind.name,
            "writes": apply_job or kind.writes,
            "unit": "tracks" if apply_job else kind.unit,
            "status": status,
            "percent": percent,
            "done": done,
            "total": total,
            "eta_seconds": eta,
            "stage": None if apply_job else stage if isinstance(stage, str) else None,
            **(_apply_job_summary(document, status, ended=ended) if apply_job else {}),
            "counting": total is None and status in {"queued", "running"},
            "controls": {
                "pause": allowed and not ended and bool(controls.get("pause")),
                "continue": allowed and (resumable if apply_job else can_continue),
                # Only offer cancellation if the shared controls expose it.
                **(
                    {"cancel": allowed and not ended and controls["cancel"] is True}
                    if "cancel" in controls
                    else {}
                ),
            },
            "continue_in_desktop": (
                status in {"interrupted", "paused"} and not resumable and not ended
                if apply_job
                else bool(controls.get("resume")) and needs_confirmation
            ),
            "view_only": not allowed,
        }

    def control_job(
        self,
        session: BrowserSession,
        origin: ListenerAddress,
        ref: str,
        action: str,
        *,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        registry = self.service.operation_runs
        run_id = self.refs.run_id(ref)
        action = DEPRECATED_JOB_ACTIONS.get(action, action)
        if action not in JOB_ACTIONS:
            raise Refusal(400, "action", "Choose Pause, Continue or Cancel.")
        document = registry.document(run_id, items_limit=0, include_result=False)
        visible, resumable, ended = self._apply_job_access(session, document)
        if not visible:
            raise Refusal(404, "not_found", "This job is not available in this tab.")
        if action == "continue" and document.get("transport") == BROWSER_APPLY:
            successor = self.apply.continue_run(session, run_id)
            continued = self.job(session, self.refs.run(successor))
            # 0.8.61's answer words: what the request did, in plain words.
            return {**continued, "outcome": "continued", "message": OUTCOME_MESSAGES["continued"]}
        summary = self._job(document, True, resumable=resumable, ended=ended)
        if action not in summary["controls"]:
            raise Refusal(400, "action", "Choose a job control that is available.")
        if not summary["controls"].get(action):
            if action == "continue" and summary["continue_in_desktop"]:
                raise Refusal(
                    409,
                    "desktop_confirmation",
                    "This job needs a new confirmation to continue. Continue it in "
                    "BeatNeat's desktop.",
                )
            raise Refusal(409, "not_now", "This job cannot do that now.", "refresh")
        # Pause stops at the job's next safe point and keeps its progress to continue; Continue
        # passes no arguments, so it never renews a confirmation.
        if action == "cancel":
            if not confirmed:
                raise Refusal(400, "confirm_cancel", "Confirm cancellation for this job.")
            result = registry.cancel(run_id)
        elif action == "pause":
            result = registry.pause(run_id)
        else:
            result = registry.resume(run_id)
        _LOG.info(
            "browser review job control",
            extra={
                "origin": origin.origin,
                "browser_session": session.session_id,
                "action": action,
                "operation": summary["title"],
            },
        )
        # 0.8.61: the shared answer says what the request did (``outcome``) and why (``message``).
        return {
            "job": self._job(result, True),
            "outcome": result.get("outcome"),
            "message": result.get("message"),
        }

    def writer(self) -> dict[str, Any]:
        readiness = getattr(self.service, "writer_readiness", None)
        # A service without writer readiness (no server lease to hand over) always writes.
        accepted = True if readiness is None else bool(readiness.document().get("writes_accepted"))
        return {
            "writes_accepted": accepted,
            "message": (
                None
                if accepted
                else "Another BeatNeat window or server is writing now. You can read "
                "Review; decisions wait until this server writes again."
            ),
        }

    def changes(self) -> int:
        with self._lock:
            return self._changes


def _not_allowed() -> Refusal:
    return Refusal(
        403,
        "not_allowed",
        "This Review session may not do that. Change Review in a browser in "
        "BeatNeat's Settings, then open Review again.",
    )


def _saved_authorization(service: Any) -> Callable[[], int | None]:
    """The saved authorization revision of Review in a browser, read from ``service``'s
    database (None when it has none to read)."""

    factory = getattr(service, "session_factory", None)
    if factory is None:
        return lambda: None

    def read() -> int | None:
        from beatneat.db.settings_repository import load_browser_review_authorization

        with factory() as session:
            return load_browser_review_authorization(session)

    return read


def _standalone_model(service: Any, settings: Callable[[], Any]) -> ReviewReadModel:
    from .projection import ReviewRevision
    from .reads import read_session_factory

    database = getattr(getattr(service, "paths", None), "database_path", None)
    reads = read_session_factory(database, service.session_factory)
    return ReviewReadModel(
        service,
        settings=settings,
        refs=RefCodec(),
        revision=ReviewRevision(reads, database),
        reads=reads,
    )


def _locks(keep: object) -> dict[str, bool]:
    if keep is None:
        return {}
    if not isinstance(keep, list) or not all(isinstance(item, str) for item in keep):
        raise Refusal(400, "keep", "Choose the values to keep from the listed fields.")
    unknown = set(keep) - set(KEEP_FIELDS)
    if unknown:
        raise Refusal(400, "keep", "Choose the values to keep from the listed fields.")
    return {f"lock_{name}": True for name in keep}


def _segments(value: object) -> list[dict[str, object]]:
    segments: list[dict[str, object]] = []
    if isinstance(value, list):
        for part in value[:64]:
            if isinstance(part, Mapping):
                segments.append(
                    {"text": str(part.get("text", ""))[:500], "bold": bool(part.get("bold"))}
                )
            elif isinstance(part, str):
                segments.append({"text": part[:500], "bold": False})
    elif isinstance(value, str):
        segments.append({"text": value[:2000], "bold": False})
    return segments


def _why_view(why: Mapping[str, Any]) -> dict[str, Any]:
    """The Why document as plain values the page renders as text (bounded)."""

    meters = []
    raw_meters = why.get("meters")
    if isinstance(raw_meters, Mapping):
        raw_meters = list(raw_meters.values())
    if isinstance(raw_meters, list):
        for meter in raw_meters[:4]:
            if isinstance(meter, Mapping):
                meters.append(
                    {
                        "label": str(meter.get("label") or meter.get("name") or "")[:80],
                        "percent": meter.get("percent"),
                        "text": str(meter.get("text") or meter.get("summary") or "")[:300],
                    }
                )
    steps = []
    raw_steps = why.get("steps")
    if isinstance(raw_steps, list):
        for step in raw_steps[:40]:
            if not isinstance(step, Mapping):
                continue
            decided = step.get("decided_by")
            checks = step.get("checks")
            steps.append(
                {
                    "field": str(step.get("field") or "")[:80],
                    "value": str(step.get("value") or "")[:500],
                    "decided_by": (
                        str(decided.get("name") or "")[:200] if isinstance(decided, Mapping) else ""
                    ),
                    "overruled": bool(step.get("overruled")),
                    "checks": [
                        str(check.get("text") if isinstance(check, Mapping) else check)[:300]
                        for check in (checks if isinstance(checks, list) else [])[:12]
                    ],
                }
            )
    sources = []
    raw_sources = why.get("sources")
    if isinstance(raw_sources, list):
        for source in raw_sources[:24]:
            if isinstance(source, Mapping):
                sources.append(
                    {
                        "name": str(source.get("name") or source.get("source") or "")[:120],
                        "verdict": str(source.get("verdict") or "")[:40],
                        "text": str(source.get("text") or source.get("summary") or "")[:300],
                    }
                )
    review = why.get("review")
    reasons = (
        [str(reason)[:300] for reason in (review.get("reasons") or [])[:12]]
        if isinstance(review, Mapping)
        else []
    )
    notes = why.get("notes")
    return {
        "verdict": _segments(why.get("verdict")),
        "meters": meters,
        "steps": steps,
        "sources": sources,
        "review_required": bool(review.get("required")) if isinstance(review, Mapping) else False,
        "reasons": reasons,
        "notes": [str(note)[:300] for note in (notes if isinstance(notes, list) else [])[:12]],
    }


def _cover_thumbnail(path: Path, size: int, modified: int) -> bytes | None:
    """A small JPEG of the file's own embedded front cover (read-only; never the network).

    The file must still be the one the inventory knows (size and modification time).
    """

    from PIL import Image

    from beatneat.audio.media import read_media_embedded_front_cover

    try:
        info = path.stat()
        if (info.st_size, info.st_mtime_ns) != (size, modified):
            return None
        cover = read_media_embedded_front_cover(path, maximum_bytes=THUMBNAIL_SOURCE_LIMIT)
    except Exception:  # an unreadable file shows the cover status text instead
        return None
    if cover is None or not cover.data or len(cover.data) > THUMBNAIL_SOURCE_LIMIT:
        return None
    try:
        with Image.open(io.BytesIO(cover.data)) as image:
            if image.width * image.height > 40_000_000:
                return None
            image.draft("RGB", (THUMBNAIL_SIDE * 2, THUMBNAIL_SIDE * 2))
            small = image.convert("RGB")
            small.thumbnail((THUMBNAIL_SIDE, THUMBNAIL_SIDE))
            out = io.BytesIO()
            small.save(out, format="JPEG", quality=85)
            return out.getvalue()
    except Exception:  # a cover that does not decode shows the status text instead
        return None


# -- the shell ----------------------------------------------------------------------------------

_SHELL: Final = Template(
    (resources.files(_ASSET_PACKAGE) / "browser_review" / "review.html").read_text(encoding="utf-8")
)
_THEMES: Final = {"midnight": "dark", "light": "light", "system": "system"}


def render_shell(*, nonce: str | None, theme: str, assets: Mapping[str, Asset], mode: str) -> str:
    """The page shell; every substitution is a fixed value, escaped for its context."""

    return _SHELL.substitute(
        theme=html.escape(_THEMES.get(theme, "system"), quote=True),
        nonce=html.escape(nonce or "", quote=True),
        mode=html.escape(mode, quote=True),
        version=html.escape(__version__, quote=True),
        css=html.escape(assets["review.css"].name, quote=True),
        js=html.escape(assets["review.js"].name, quote=True),
        icon=html.escape(assets["icon.svg"].name, quote=True),
        ofl_barlow=html.escape(assets["Barlow-OFL.txt"].name, quote=True),
        ofl_sans=html.escape(assets["IBMPlexSans-OFL.txt"].name, quote=True),
        ofl_mono=html.escape(assets["IBMPlexMono-OFL.txt"].name, quote=True),
    )


# -- the app ------------------------------------------------------------------------------------


def _json(document: Mapping[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(dict(document), status_code=status)


def _refused(refusal: Refusal) -> JSONResponse:
    """A refusal's JSON answer. It never expires the session cookie, a 401 included: the
    browser's other tabs share that cookie, and it may be a newer tab's by now."""

    document: dict[str, Any] = {"error": refusal.code, "message": refusal.message}
    if refusal.action:
        document["action"] = refusal.action
    return _json(document, refusal.status)


def _busy() -> Refusal:
    return Refusal(503, "busy", BUSY_MESSAGE, "retry")


async def _body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise Refusal(413, "too_large", "This request is too large.")
    try:
        document = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Refusal(400, "body", "This request is not supported.") from None
    if not isinstance(document, dict):
        raise Refusal(400, "body", "This request is not supported.")
    return document


def _query(request: Request) -> QueueQuery:
    params = request.query_params
    try:
        return QueueQuery.parse(
            state=params.get("state"),
            facets=params.get("facets"),
            search=params.get("q"),
            sort=params.get("sort"),
            descending=params.get("desc") == "1",
        )
    except ValueError as error:
        raise Refusal(400, "query", str(error)) from None


def create_browser_review_app(runtime: BrowserReviewRuntime) -> ReviewGuard:
    """The Review app for ``runtime``, behind its guard."""

    async def guarded(
        call: Callable[[], Any],
        *,
        limiter: anyio.CapacityLimiter | None = None,
        admit: Callable[[], None] | None = None,
    ) -> Any:
        """``call`` on a worker thread of ``limiter`` (the reads' by default), timed; a request
        that cannot get a worker within ``QUEUE_SECONDS`` answers busy. ``admit`` runs on that
        thread first, once the slot is taken: a write's authority is checked there again,
        after any wait behind another write and before the operation starts."""

        chosen = limiter or runtime.read_limiter
        busy = int(chosen.borrowed_tokens)
        entered = time.perf_counter()
        try:
            with anyio.fail_after(QUEUE_SECONDS):
                await chosen.acquire()
        except TimeoutError:
            raise ReadsBusy from None

        def admitted() -> Any:
            with runtime.model.answering():
                if admit is not None:
                    admit()
                return call()

        try:
            result, begun, ended, sql, statements = await anyio.to_thread.run_sync(
                timed_call, admitted, limiter=runtime.thread_limiter
            )
        finally:
            chosen.release()
        timing = CURRENT.get()
        if timing is not None:
            timing.add(
                queue=begun - entered, run=ended - begun, sql=sql, statements=statements, busy=busy
            )
        return result

    def handler(function: Callable[[Request], Any]) -> Callable[[Request], Any]:
        async def wrapped(request: Request) -> Response:
            timing = RequestTiming()
            token = CURRENT.set(timing)
            try:
                response = await answer(request)
            finally:
                CURRENT.reset(token)
            response.headers["Server-Timing"] = timing.header()
            if timing.total >= SLOW_SECONDS:
                _LOG.info(
                    "browser review slow request",
                    extra={"route": request.url.path, **timing.document()},
                )
            return response

        async def answer(request: Request) -> Response:
            try:
                result: Response = await function(request)
                return result
            except (ReadsBusy, SQLAlchemyTimeout):
                return _refused(_busy())
            except ApplyRefused as refusal:
                return _refused(Refusal(409, "apply_refused", str(refusal)))
            except LaneUnavailableError:
                return _refused(_busy())
            except OperationalError as error:
                if not sqlite_library.sqlite_error_is(
                    error, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED
                ):
                    if request.url.path.startswith(("/review/api/apply/", "/review/api/jobs/")):
                        _LOG.warning("browser Review database read failed")
                    else:
                        _LOG.exception("browser review request failed")
                    return _refused(
                        Refusal(500, "failed", "Review could not answer. Refresh the page.")
                    )
                return _refused(_busy())
            except Refusal as refusal:
                return _refused(refusal)
            except StaleReference as error:
                return _refused(Refusal(410, "stale", str(error), "refresh"))
            except ReviewChanged as error:
                return _refused(Refusal(409, "review_changed", str(error), "refresh"))
            except WriterLeaseUnavailableError:
                return _refused(
                    Refusal(
                        503,
                        "writer_busy",
                        "Another BeatNeat window or server is writing now. Try again when "
                        "it has finished, or decide in that window.",
                    )
                )
            except ValueError as error:
                return _refused(Refusal(400, "refused", _plain(error)))
            except Exception as error:
                if request.url.path.startswith(("/review/api/apply/", "/review/api/jobs/")):
                    _LOG.warning(
                        "browser Apply request failed", extra={"failure": type(error).__name__}
                    )
                else:
                    _LOG.exception("browser review request failed")
                return _refused(
                    Refusal(500, "failed", "Review could not answer. Refresh the page.", "refresh")
                )

        return wrapped

    @handler
    async def page(request: Request) -> Response:
        address = runtime.address(request)
        settings = await guarded(runtime.settings)
        mode = str(getattr(settings, "browser_review_mode", "off"))
        nonce = None if mode == "off" else runtime.store.issue_nonce(address.origin)
        shell = render_shell(
            nonce=nonce,
            theme=str(getattr(settings, "theme", "system")),
            assets=runtime.assets,
            mode=mode,
        )
        return Response(shell, media_type="text/html; charset=utf-8")

    @handler
    async def asset(request: Request) -> Response:
        name = request.path_params.get("name")
        for item in runtime.assets.values():
            if item.name == name:
                return Response(
                    item.data,
                    media_type=item.content_type,
                    headers={"x-review-cacheable": "1"},
                )
        raise Refusal(404, "not_found", "Not found.")

    @handler
    async def exchange(request: Request) -> Response:
        address = runtime.address(request)
        body = await _body(request)
        # Read now, with the credential and the authorization revision (a sign-in is rare).
        settings = await guarded(runtime.refresh)
        mode = str(getattr(settings, "browser_review_mode", "off"))
        if mode == "off":
            raise Refusal(403, "off", "Review in a browser is off.")
        lifetime, idle = session_limits(settings)
        try:
            made = runtime.store.exchange(
                str(body.get("code") or ""),
                str(body.get("nonce") or ""),
                address.origin,
                lifetime_seconds=lifetime,
                idle_seconds=idle,
                allowed=permissions_for(settings),
                mode=mode,
                previous_cookie=request.cookies.get(COOKIE_NAME),
            )
        except SessionRefused as refused:
            raise Refusal(401, refused.reason, refused.message, "sign_in") from None
        response = _json(
            {
                "proof": made.proof,
                "permissions": sorted(made.session.permissions),
                "replaced": made.replaced,
            }
        )
        response.set_cookie(
            COOKIE_NAME,
            made.cookie,
            max_age=int(lifetime),
            path="/review",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return response

    @handler
    async def sign_out(request: Request) -> Response:
        session = await runtime.require(request, activity=False)
        runtime.store.sign_out(session)
        response = _json({"signed_out": True})
        response.delete_cookie(COOKIE_NAME, path="/review", secure=True, httponly=True)
        return response

    @handler
    async def session_info(request: Request) -> Response:
        session = await runtime.require(request, activity=False)
        settings = await guarded(runtime.settings)
        current = permissions_for(settings)
        writer = await guarded(runtime.writer)
        lifetime, idle = session_limits(settings)
        now = runtime.clock()
        return _json(
            {
                "signed_in": True,
                "permissions": sorted(session.effective(current)),
                "mode": session.mode,
                "writer": writer,
                "shortcuts": bool(getattr(settings, "browser_review_single_key_shortcuts", True)),
                "k_key": str(getattr(settings, "review_k_key", "keep")),
                "thumbnails": bool(getattr(settings, "browser_review_cover_thumbnails", True)),
                "full_paths": bool(getattr(settings, "browser_review_full_paths", False)),
                "ends_in_seconds": max(
                    0, int(session.created_at + min(session.lifetime_seconds, lifetime) - now)
                ),
                "idle_seconds": int(min(session.idle_seconds, idle)),
                "apply": "browser" if session.allows(APPLY, current) else "desktop",
                "page_size": PAGE_SIZE,
                "facet_groups": [
                    [
                        group.key,
                        group.label,
                        [
                            [facet.key, facet.label]
                            for facet in group.facets
                            if facet.key != "issue:letters"
                            or getattr(settings, "review_garbled_letters", False)
                        ],
                    ]
                    for group in GROUPS
                ],
            }
        )

    @handler
    async def queue(request: Request) -> Response:
        session = await runtime.require(request)
        query = _query(request)
        params = request.query_params
        try:
            limit = int(params.get("limit") or PAGE_SIZE)
        except ValueError:
            raise Refusal(400, "query", "A page holds 1 to 100 rows.") from None
        current = runtime.ticket(session, "queue")

        def read() -> dict[str, Any]:
            if not current():
                raise Refusal(409, "superseded", "A newer request replaced this one.")
            return runtime.queue(session, query, params.get("cursor") or None, limit)

        return _json(await guarded(read))

    @handler
    async def counts(request: Request) -> Response:
        session = await runtime.require(request, activity=False)
        query = _query(request)
        current = runtime.ticket(session, "counts")

        def read() -> dict[str, Any]:
            if not current():
                raise Refusal(409, "superseded", "A newer request replaced this one.")
            return runtime.model.counts(query, runtime.skipped_ids(session))

        return _json(await guarded(read))

    @handler
    async def row(request: Request) -> Response:
        session = await runtime.require(request)
        ref = str(request.path_params["ref"])
        return _json(await guarded(lambda: runtime.detail(session, ref)))

    @handler
    async def why(request: Request) -> Response:
        await runtime.require(request)
        ref = str(request.path_params["ref"])
        return _json(await guarded(lambda: runtime.why(ref)))

    @handler
    async def cover(request: Request) -> Response:
        await runtime.require(request, activity=False)
        ref = str(request.path_params["ref"])
        image = await guarded(lambda: runtime.thumbnail(ref), limiter=runtime.cover_limiter)
        if image is None:
            raise Refusal(404, "no_cover", "No cover thumbnail.")
        return Response(image, media_type="image/jpeg")

    @handler
    async def decide(request: Request) -> Response:
        body = await _body(request)
        action = str(body.get("action") or "")
        # Skip and its undo are the tab's own list: one permission for both directions.
        permission = VIEW if action in {"skip", "unskip"} else DECIDE
        session = await runtime.require(request, permission)
        address = runtime.address(request)
        ref = str(body.get("ref") or "")
        result = await guarded(
            lambda: runtime.decide(
                session,
                address,
                ref,
                action,
                body.get("precondition"),
                body.get("keep"),
                body.get("date_choice"),
            ),
            limiter=runtime.write_limiter,
            admit=lambda: runtime.admit(session, permission),
        )
        return _json(result)

    @handler
    async def bulk_preview(request: Request) -> Response:
        body = await _body(request)
        action = str(body.get("action") or "")
        session = await runtime.require(request, VIEW if action == "skip" else DECIDE)
        result = await guarded(lambda: runtime.bulk_preview(session, action, body.get("refs")))
        return _json(result)

    @handler
    async def bulk_commit(request: Request) -> Response:
        body = await _body(request)
        with runtime._lock:
            pending = runtime._bulk.get(str(body.get("token")))
        permission = DECIDE if pending is not None and pending.action != "skip" else VIEW
        session = await runtime.require(request, permission)
        address = runtime.address(request)
        result = await guarded(
            lambda: runtime.bulk_commit(session, address, body.get("token")),
            limiter=runtime.write_limiter,
            admit=lambda: runtime.admit(session, permission),
        )
        return _json(result)

    @handler
    async def apply_request(request: Request) -> Response:
        session = await runtime.require(request, APPLY)
        body = await _body(request)
        action = request.url.path.rsplit("/", 1)[-1]
        if action == "preview":
            if set(body) != {"refs"}:
                raise Refusal(400, "selection", "Select the approved tracks for this Apply.")
            return _json(
                await guarded(
                    lambda: runtime.apply.preview(session, body["refs"]),
                    limiter=runtime.apply_preview_limiter,
                )
            )
        preview = _apply_reference(body.get("preview"))
        if action == "attempt":
            if set(body) != {"preview", "grant"}:
                raise Refusal(400, "body", "Open the Apply preview to check its status.")
            grant = _apply_reference(body.get("grant"))
            attempt = runtime.apply.store.attempt(session, preview, grant)
            if attempt is None:
                raise ApplyRefused(
                    "No Apply was recorded for this confirmation. Check desktop Activity."
                )
            status, run_id = attempt
            return _json(
                {"status": status, "job": None if run_id is None else runtime.refs.run(run_id)}
            )
        if action != "confirm" and set(body) != {"preview"}:
            raise Refusal(400, "body", "This Apply request is not supported.")
        if action == "verify":
            await guarded(lambda: runtime.apply.begin_verification(session, preview))
            return _json({"requested": True})
        if action == "state":
            return _json(await guarded(lambda: runtime.apply.verification_state(session, preview)))
        if action == "cancel":
            runtime.apply.store.cancel(session, preview)
            return _json({"cancelled": True})
        retire = body.get("retire_originals")
        if set(body) != {"preview", "grant", "retire_originals"} or type(retire) is not bool:
            raise Refusal(400, "body", "Confirm the exact Apply preview first.")
        grant = _apply_reference(body.get("grant"))
        status, run_id = await guarded(
            lambda: runtime.apply.confirm(session, preview, grant, retire_originals=retire),
            limiter=runtime.write_limiter,
        )
        return _json(
            {"status": status, "job": None if run_id is None else runtime.refs.run(run_id)}
        )

    @handler
    async def jobs(request: Request) -> Response:
        session = await runtime.require(request, activity=False)
        return _json(await guarded(lambda: runtime.jobs(session)))

    @handler
    async def job(request: Request) -> Response:
        session = await runtime.require(request, activity=False)
        ref = str(request.path_params["ref"])
        return _json(await guarded(lambda: runtime.job(session, ref)))

    @handler
    async def control(request: Request) -> Response:
        body = await _body(request)
        session = await runtime.require(request, JOBS)
        address = runtime.address(request)
        ref = str(request.path_params["ref"])
        result = await guarded(
            lambda: runtime.control_job(
                session,
                address,
                ref,
                str(body.get("action") or ""),
                confirmed=body.get("confirmed") is True,
            ),
            limiter=runtime.write_limiter,
            admit=lambda: runtime.admit(session, JOBS),
        )
        return _json(result)

    @handler
    async def events(request: Request) -> Response:
        session = await runtime.require(request, activity=False)

        def tick() -> Any:
            # The settings (cached for a second) carry the authority checks with them: a
            # changed credential or authorization revision ends the session here at once.
            runtime.settings()
            return runtime.model.revision.current()

        async def stream() -> AsyncIterator[bytes]:
            started = runtime.clock()
            last: tuple[object, ...] | None = None
            beat = 0
            while runtime.clock() - started < FEED_SECONDS:
                if not runtime.store.alive(session):
                    yield b'{"type":"ended"}\n'
                    return
                if await request.is_disconnected():
                    return
                revision = await anyio.to_thread.run_sync(tick, limiter=runtime.read_limiter)
                if not runtime.store.alive(session):
                    yield b'{"type":"ended"}\n'
                    return
                writer = await anyio.to_thread.run_sync(runtime.writer)
                state = (revision, writer["writes_accepted"], session.revision)
                beat += 1
                if state != last:
                    last = state
                    yield (
                        json.dumps(
                            {
                                "type": "revision",
                                "revision": revision,
                                "writes_accepted": writer["writes_accepted"],
                                "skipped": session.revision,
                            }
                        ).encode()
                        + b"\n"
                    )
                elif beat % 15 == 0:
                    yield b'{"type":"heartbeat"}\n'
                await asyncio.sleep(EVENT_SECONDS)
            yield b'{"type":"reconnect"}\n'

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    async def not_found(request: Request, exc: Exception) -> Response:
        return _refused(Refusal(404, "not_found", "Not found."))

    routes = [
        Route("/review", page, methods=["GET"]),
        Route("/review/", page, methods=["GET"]),
        Route("/review/assets/{name}", asset, methods=["GET"]),
        Route("/review/session/exchange", exchange, methods=["POST"]),
        Route("/review/session/sign-out", sign_out, methods=["POST"]),
        Route("/review/api/session", session_info, methods=["GET"]),
        Route("/review/api/queue", queue, methods=["GET"]),
        Route("/review/api/counts", counts, methods=["GET"]),
        Route("/review/api/rows/{ref}", row, methods=["GET"]),
        Route("/review/api/rows/{ref}/why", why, methods=["GET"]),
        Route("/review/api/rows/{ref}/cover", cover, methods=["GET"]),
        Route("/review/api/decide", decide, methods=["POST"]),
        Route("/review/api/bulk/preview", bulk_preview, methods=["POST"]),
        Route("/review/api/bulk/commit", bulk_commit, methods=["POST"]),
        *[
            Route(f"/review/api/apply/{action}", apply_request, methods=["POST"])
            for action in ("preview", "verify", "state", "cancel", "confirm", "attempt")
        ],
        Route("/review/api/jobs", jobs, methods=["GET"]),
        Route("/review/api/jobs/{ref}", job, methods=["GET"]),
        Route("/review/api/jobs/{ref}/control", control, methods=["POST"]),
        Route("/review/api/events", events, methods=["GET"]),
    ]
    app = Starlette(routes=routes, exception_handlers={404: not_found, 405: not_found})
    return ReviewGuard(app, runtime.bound)


def _apply_job_summary(
    document: Mapping[str, Any], status: str, *, ended: bool = False
) -> dict[str, Any]:
    run_id = str(document.get("run_id") or "")
    reference = run_id[:8]
    if ended:
        # 0.8.62: a shared Cancel ended this interrupted Apply; it no longer continues.
        message = "Cancelled: this Apply does not continue. See desktop Activity for its result."
    elif status in {"paused", "cancelled"}:
        return {"apply_reference": reference, **_stopped_apply_summary(document, status)}
    elif status == "completed":
        message = "Applied verified changes. Find this change in desktop Activity."
    elif status in {"failed", "refused", "interrupted"}:
        error = document.get("error") or {}
        detail = error.get("detail") or {}
        if error.get("browser_apply_refused") or detail.get("write_refusal"):
            message = "Apply was refused before writing. Review the selection again."
        elif detail.get("files_restored") is True:
            message = "The attempt stopped and restored the affected files. See desktop Activity."
        elif detail.get("recovery_required") is True or status == "interrupted":
            message = "This change needs a recovery check. Open desktop Activity."
        else:
            message = "Apply could not finish. Open desktop Activity to check the result."
    elif status == "running":
        progress = document.get("progress") or {}
        message = (
            "Writing verified changes."
            if (progress.get("done") or 0) > 0
            else "Checking files and preparing verified changes."
        )
    else:
        message = "See desktop Activity for this Apply."
    return {"apply_message": message, "apply_reference": reference}


def _stopped_apply_summary(document: Mapping[str, Any], status: str) -> dict[str, Any]:
    """Count only files that stayed written. The last progress tick can precede a rollback.

    A stop before the tag write has no ``stopped`` key. During Bulk Apply an explicit null
    means the writer put the batch back, otherwise each kept receipt has its own Undo. Leave
    receipt paths and the service's detailed message in desktop Activity.
    """

    result = document.get("result") or {}
    progress = document.get("progress") or {}
    total = document.get("item_count") or progress.get("total")
    if type(total) is not int or total <= 0:
        total = None
    unknown = {
        "apply_message": "Apply stopped. Check desktop Activity for the result.",
        "done": None,
        "total": None,
        "percent": None,
        "eta_seconds": None,
    }
    if not isinstance(result, Mapping) or (not result and progress.get("done")):
        return unknown
    stopped = result.get("stopped")
    done = 0
    if stopped is not None:
        kept = stopped.get("kept") if isinstance(stopped, Mapping) else None
        if not isinstance(kept, list) or len(kept) > (total or 0):
            return unknown
        done = len(kept)
    if "stopped" in result and stopped is None:
        message = (
            "BeatNeat put back the whole batch. Changes to a shared playlist file "
            "must be undone together. See desktop Activity for the result."
        )
    elif done:
        message = (
            f"Stopped after {done} of {total} files. "
            "The written files stay, each with its Undo in Activity."
        )
    elif status == "paused":
        message = (
            "Paused before any tags were written. It needs a new confirmation to continue: "
            "apply these tracks from desktop Review, or Cancel."
        )
    else:
        message = "Cancelled before any tags were written. See desktop Activity for its result."
    if not done and not ("stopped" in result and stopped is None):
        message += _kept_repairs(result)
    return {
        "apply_message": message,
        "done": done,
        "total": total,
        "percent": round(100.0 * done / total, 1) if total else None,
        "eta_seconds": None,
    }


def _kept_repairs(result: Mapping[str, Any]) -> str:
    """The files an ended Apply changed although it wrote no tags, as a count without paths."""

    def files(key: str) -> int:
        entries = result.get(key)
        if not isinstance(entries, list):
            return 0
        return len({str(item.get("path")) for item in entries if isinstance(item, Mapping)})

    repaired, unfinished = files("repairs_kept"), files("not_put_back")
    words = ""
    if repaired:
        words = (
            " 1 damaged file was repaired first and stays repaired, with its Undo in Activity."
            if repaired == 1
            else f" {repaired} damaged files were repaired first and stay repaired, "
            "each with its Undo in Activity."
        )
    if unfinished:
        words += (
            " 1 file isn't back as it was. Open desktop Activity."
            if unfinished == 1
            else f" {unfinished} files aren't back as they were. Open desktop Activity."
        )
    return words


def _apply_reference(value: object) -> str:
    if not isinstance(value, str) or len(value) != 43 or not value.isascii():
        raise Refusal(400, "reference", "Open this Apply preview again.")
    return value


def _plain(error: Exception) -> str:
    text = str(error).strip() or "This request was refused."
    return text[:400]


__all__ = [
    "BACKGROUND_HEADER",
    "BUSY_MESSAGE",
    "COOKIE_NAME",
    "CREDENTIAL_SECONDS",
    "KEEP_REASON",
    "PROOF_HEADER",
    "TOKEN_CHANGED_MESSAGE",
    "BrowserReviewRuntime",
    "Refusal",
    "create_browser_review_app",
    "packaged_assets",
    "render_shell",
]
