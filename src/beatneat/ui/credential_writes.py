"""Keys in a read-only window (0.8.58).

Example: the AcoustID user key could not be saved while the automation server held the
database writer lease, so the window was read-only. The credential store (Windows Credential
Manager) needs no writer lease, so a read-only window stores and clears keys itself: the AcoustID
application and user keys, Plex, Discogs and the other online sources, the GitHub token, the AI
providers and the media servers. What else a change of key touches goes where it can:

* a settings reference saved with the key (``acoustid_credential_ref`` and the like) is saved
  through the automation server's ``settings.update`` when that server holds the lease, as the
  server-backed Review and track actions route their writes; with no writer to ask, the row says
  that the next Save saves it once this window can write;
* the database records a writable window clears beside a new key (a rejected key's stored record,
  the Plex live-test proof) are left to the writer: this window forgets the rejection in memory
  (``CredentialHealth.forget`` without a cache) and the writer clears its record on its next
  successful request.

The row shows the stored state at once. No key value is shown, logged or sent anywhere but the
credential store: the server is sent only the reference (``keyring:<service>/<name>``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject

from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.providers.cache import ProviderCache

SAVING_ON_SERVER: Final = "Key stored · saving its reference through the automation server…"
SAVED_ON_SERVER: Final = "Its reference was saved through the automation server."
WAITS_FOR_SAVE: Final = (
    "Key stored. This window is read-only, so its reference is saved by the next Save once this "
    "window can write (or Take over writing, then Save)."
)
SERVER_REFUSED: Final = (
    "Key stored. The automation server did not save its reference ({reason}). Save Settings once "
    "this window can write."
)


@dataclass(frozen=True, slots=True)
class _ReferenceSave:
    field: str
    reference: str | None
    holder: LeaseHolder
    show: Callable[[str], None]
    saved_text: str
    on_saved: Callable[[], None] | None


class CredentialReferences(QObject):
    """Where a stored or cleared key's reference and records go (see the module)."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self._queue: list[_ReferenceSave] = []
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._saved)
        self._runner.failed.connect(self._refused)

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def read_only(self) -> bool:
        """Whether this window may not write the database now (another process holds the lease,
        or its recovery has not finished)."""

        return getattr(self._window, "database_writer_state", "ready") != "ready"

    def cache(self) -> ProviderCache | None:
        """The provider cache a new key's records are cleared in: none while read-only (the
        writer clears them on its next successful request)."""

        factory = getattr(self._window, "_session_factory", None)
        if factory is None or self.read_only():
            return None
        from beatneat.application.provider_runtime import TransactionalProviderCache

        return TransactionalProviderCache(factory)

    def settle(
        self,
        field: str,
        reference: str | None,
        *,
        show: Callable[[str], None],
        saved_text: str,
        unsaved_text: str,
        on_saved: Callable[[], None] | None = None,
    ) -> None:
        """After a key was stored or cleared, say what happens to its reference and save it
        through the automation server when this window is read-only.

        ``saved_text``: the key is in use now (the saved reference already names it).
        ``unsaved_text``: a writable window; the reference is saved with Settings.

        0.8.64 (owner, T1019b): Safe Mode offers no key storage, so nothing is saved here or sent
        to the automation server for a Safe Mode window.
        """

        if getattr(self._window, "_safe_mode", False):
            from beatneat.ui.settings_credentials import SAFE_MODE_KEY_REASON

            show(SAFE_MODE_KEY_REASON)
            return
        settings = self._window._user_settings
        if getattr(settings, field) == reference:
            show(saved_text)
            return
        if not self.read_only():
            show(unsaved_text)
            return
        lease = getattr(self._window, "writer_lease_controller", None)
        holder = None if lease is None else lease.tool_server_holder()
        if holder is None:
            show(WAITS_FOR_SAVE)
            return
        show(SAVING_ON_SERVER)
        self._queue.append(_ReferenceSave(field, reference, holder, show, saved_text, on_saved))
        self._next()

    def _next(self) -> None:
        if self._runner.busy or not self._queue:
            return
        job = self._queue[0]
        lease = self._window.writer_lease_controller

        def save(_progress: object) -> str:
            writer = lease.connect_tool_server(expected_holder=job.holder)
            if writer is None:
                raise RuntimeError("the automation server no longer holds the writer lease")
            writer.call("settings.update", {"changes": {job.field: job.reference}})
            return job.field

        self._runner.start("credential_reference", save)

    def _saved(self, _phase: str, _result: object) -> None:
        job = self._queue.pop(0)
        window = self._window
        window._user_settings = window._user_settings.model_copy(update={job.field: job.reference})
        # 0.8.64: the server saved it, so it is part of what this window last read or saved.
        base = getattr(window, "_settings_base", None)
        if base is not None:
            window._settings_base = base.model_copy(update={job.field: job.reference})
        tracker = getattr(window, "settings_change_tracker", None)
        if tracker is not None:
            tracker.refresh()
        if job.on_saved is not None:
            job.on_saved()
        job.show(f"{job.saved_text} {SAVED_ON_SERVER}".strip())
        self._next()

    def _refused(self, _phase: str, message: str) -> None:
        job = self._queue.pop(0)
        reason = " ".join(message.split())[:200] or "no reason given"
        job.show(SERVER_REFUSED.format(reason=reason))
        self._next()


__all__ = [
    "SAVED_ON_SERVER",
    "SAVING_ON_SERVER",
    "SERVER_REFUSED",
    "WAITS_FOR_SAVE",
    "CredentialReferences",
]
