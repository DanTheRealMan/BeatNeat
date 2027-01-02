"""The main window's banners: what used to pop up without a click now waits in the banner area.

``WindowBanners`` owns the shell's ``BannerArea`` (``ui/shell_banners.py``) and knows the
window's states, so ``main_window`` only calls it (small hooks, 0.8.15):

* **Read-only** (another process holds the database writer lease): a warning banner (0.8.17:
  the red edge of the Blocked badge) with a padlock and **Take over
  writing…** (the existing flow) while a route to the holder exists, or the holder's own
  explanation when there is none; while a take-over runs it shows its progress and **Stop waiting
  for the server**. A failed startup recovery is a danger banner. Dismissed, it stays away until
  the lease is lost again after this window held it (the "Read-only" title and chip stay either
  way).
* **Cache volume nearly full**: a warning below ``cache_space_warning_percent`` free (15 %), a
  danger banner below ``cache_space_danger_percent`` (5 %), with **Open cache settings**
  (retention) and **Show disk space** (Settings > Identification and research). Dismissed, it stays
  away until free space falls past the next step below the warning (15, 10, 5, 2, 1 %, and the
  two thresholds); at or above the warning it goes. The free space is checked again every
  ``CACHE_SPACE_CHECK_MS`` (one cheap volume query, no cache walk) while the window is open.
* **Problems from background work** (a worker's failure, a refused write, a take-over that left
  the window read-only, Plex attention, an interrupted transaction found at startup, a coverage
  check's findings): warning or danger banners, one per kind, updated in place when it happens
  again. Successes that used to open a box are completion messages (``ShellWiring.announce``).

``shutdown`` (the window's close or deletion) stops the free-space timer and removes every
banner.

Home's Configuration and health carries cache-space, rejected-key, crash report, startup
transaction-recovery and startup database (restore and making the database smaller) notices.
Library and Review omit those notices from the shell stack.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, Protocol

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.automation.desktop_server import SERVER_MODE_LABEL
from beatneat.db.writer_lease import LeaseHolder
from beatneat.providers.acoustid import (
    acoustid_rejection_title,
)
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import WriterOffer, read_only_reason
from beatneat.ui.desktop_writer import READ_ONLY_SUMMARY, read_only_details, read_only_title
from beatneat.ui.library_coverage_notice import coverage_audit_details
from beatneat.ui.notices import show_notice
from beatneat.ui.recovery_refusal import recovery_refusal
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_credentials import read_credential_availability
from beatneat.ui.shell_banners import Banner, BannerAction, BannerArea, BannerSpec, BannerTone

if TYPE_CHECKING:
    from beatneat.application.recovery_attention import RecoveryAttentionReport

# The steps (percent of the cache volume free) the banner shows again at as free space falls
# below the warning threshold (0.8.17: 15, 10, 5, 2 and 1 %).
CACHE_SPACE_LADDER: Final[tuple[float, ...]] = (15.0, 10.0, 5.0, 2.0, 1.0)
DEFAULT_WARNING_PERCENT: Final = 15
DEFAULT_DANGER_PERCENT: Final = 5
CACHE_SPACE_CHECK_MS: Final = 10 * 60 * 1000

WRITER_KEY: Final = "writer"
# 0.9.13: the notice of a failed database backup, whatever the language of its title.
BACKUP_PROBLEM: Final = "problem:backup"
CACHE_SPACE_KEY: Final = "cache-space"
WRITE_REFUSED_KEY: Final = "write-refused"
TAKEOVER_KEY: Final = "writer-takeover"
DRAIN_CANCEL_KEY: Final = "drain-cancel"
RECOVERY_KEY: Final = "transaction-recovery"
CRASH_REPORT_KEY: Final = "crash-report"
COVERAGE_KEY: Final = "library-coverage"
# 0.8.63: approvals a failed Apply marked as used although it put the files back.
ROLLED_BACK_APPROVALS_KEY: Final = "rolled-back-approvals"
# 0.8.64: a final frame repair whose cleanup waits ("A repair's cleanup is waiting").
REPAIR_CLEANUP_KEY: Final = "repair-cleanup"
# 0.8.x (unreleased): one banner per keyed provider whose key the provider rejected.
PROVIDER_KEY_PREFIX: Final = "provider-key:"
PROVIDER_KEY_CHECK_MS: Final = 60 * 1000
# provider -> (Settings group, the control to focus, the action's words)
_PROVIDER_KEY_SETTINGS: Final[dict[str, tuple[str, str, str]]] = {
    "acoustid": ("identification", "storeAcoustidCredentialButton", "Open AcoustID settings"),
    "discogs": ("identification", "storeDiscogsResearchCredentialButton", "Open Discogs settings"),
    "plex": ("plex", "storePlexCredentialButton", "Open Plex settings"),
}

TAKE_OVER_LABEL: Final = msg.SETTINGS_ACTION_TAKE_OVER.text
STOP_TAKEOVER_LABEL: Final = "Stop waiting for the server"


class _Writer(Protocol):
    @property
    def state(self) -> str: ...

    @property
    def holder(self) -> str | None: ...

    @property
    def recovery_error(self) -> str | None: ...


def cache_space_steps(
    warning: float = DEFAULT_WARNING_PERCENT, danger: float = DEFAULT_DANGER_PERCENT
) -> tuple[float, ...]:
    """The steps below the warning threshold, highest first: the warning itself, the ladder's
    steps under it and the danger threshold (when it is under the warning)."""

    steps = {float(warning), *(step for step in CACHE_SPACE_LADDER if step < warning)}
    if danger < warning:
        steps.add(float(danger))
    return tuple(sorted(steps, reverse=True))


# The default steps (15, 10, 5, 2 and 1 %).
CACHE_SPACE_STEPS: Final[tuple[float, ...]] = cache_space_steps()


def cache_space_step(
    free_percent: float,
    warning: float = DEFAULT_WARNING_PERCENT,
    danger: float = DEFAULT_DANGER_PERCENT,
) -> float | None:
    """The lowest step ``free_percent`` is below, or None at the warning threshold and above."""

    below = [step for step in cache_space_steps(warning, danger) if free_percent < step]
    return min(below) if below else None


def cache_space_thresholds(settings: object) -> tuple[float, float]:
    """(warning, danger) from the settings (``cache_space_warning_percent``,
    ``cache_space_danger_percent``); the danger threshold never counts above the warning."""

    warning = float(getattr(settings, "cache_space_warning_percent", DEFAULT_WARNING_PERCENT))
    danger = float(getattr(settings, "cache_space_danger_percent", DEFAULT_DANGER_PERCENT))
    return warning, min(danger, warning)


def compact_refusal(message: str) -> str:
    """A refusal without the read-only reason the banner's title already says (0.8.x, part Y):
    "Not approved · read-only: the automation server is writing. Take over writing to approve
    here, or approve through the server." becomes "Not approved · Take over writing to approve
    here, or approve through the server."; any other refusal is kept whole."""

    head, separator, rest = message.partition(" · read-only: ")
    if not separator:
        return message
    _reason, period, advice = rest.partition(". ")
    return f"{head} · {advice}" if period and advice else message


def _recovery_spec(
    report: RecoveryAttentionReport,
    open_activity: Callable[[], None],
    check_and_resolve: Callable[[], None] | None,
) -> BannerSpec:
    """The transaction recovery notice: the files in plain words and Check and resolve."""

    from beatneat.ui.recovery_notice import notice_text

    actions = (
        (
            BannerAction(
                msg.ACTIVITY_BANNER_RESOLVE(),
                check_and_resolve,
                name="transactionRecoveryCheckButton",
                tooltip=(
                    "See each affected file as it is now, settle what BeatNeat can prove and "
                    "mark the rest as resolved. No file is changed."
                ),
            ),
        )
        if check_and_resolve is not None and any(not item.album_move for item in report.items)
        else ()
    )
    return BannerSpec(
        key=RECOVERY_KEY,
        tone="warning",
        title=msg.RECOVERY_ATTENTION(),
        text=notice_text(report),
        actions=(
            *actions,
            BannerAction(
                msg.HOME_RUN_ACTIVITY(),
                open_activity,
                name="transactionRecoveryOpenButton",
                tooltip="Activity's journal: the recovery list with each transaction.",
            ),
        ),
        state=f"{report.total}-{report.projection_blocked}-{report.recovery_required}",
        name="transactionRecoveryBanner",
        health_notice=True,
    )


class WindowBanners(QObject):
    """The window's banners (see the module docstring)."""

    def __init__(
        self,
        window: Any,
        *,
        free_percent: Callable[[], float | None] | None = None,
        check_interval_ms: int = CACHE_SPACE_CHECK_MS,
    ) -> None:
        super().__init__(window)
        self._window = window
        self.area = BannerArea(window if isinstance(window, QWidget) else None)
        self._free_percent = free_percent
        self._serial = itertools.count(1)
        self._writer_epoch = 0
        self._writer_blocked = False
        # 0.8.x (unreleased; part Y): the read-only banner's last arguments and the newest
        # refusal folded into it (the two banners took about 400 px at Large text and 1024 px).
        self._writer_shown: tuple[Any, WriterOffer, bool, str, bool, str] | None = None
        self._writer_refusal: str | None = None
        self._writer_refusals = 0
        self._cache_following = False
        self._shut_down = False
        # 0.8.61: the transaction recovery notice's actions, so a re-read can update it.
        self._recovery_actions: tuple[Callable[[], None], Callable[[], None] | None] | None = None
        self._space_timer = QTimer(self)
        self._space_timer.setInterval(max(1, check_interval_ms))
        self._space_timer.timeout.connect(self.check_free_space)
        # 0.8.x (unreleased): the rejected provider keys (``follow_provider_credentials``).
        self._key_reader: Callable[[], Mapping[str, Any]] | None = None
        self._key_refresh_pending = False
        self._key_timer = QTimer(self)
        self._key_timer.setInterval(PROVIDER_KEY_CHECK_MS)
        self._key_timer.timeout.connect(self.check_provider_credentials)
        # 0.8.33: the desktop application reads the keys' state off the GUI thread (a database
        # read: 1.3 s of the start on production); created on the first check.
        self._key_runner: TaskRunner | None = None

    # General -----------------------------------------------------------------------------------

    def show(self, spec: BannerSpec) -> Banner | None:
        return None if self._shut_down else self.area.show_banner(spec)

    def banner(self, key: str) -> Banner | None:
        return self.area.banner(key)

    def problem(
        self,
        title: str,
        message: str,
        *,
        tone: BannerTone | None = None,
        key: str = "",
        name: str = "operationProblemBanner",
        actions: tuple[BannerAction, ...] = (),
        health_notice: bool = False,
    ) -> Banner | None:
        """A problem that background work ran into: shown (again) every time it happens.

        Without a ``tone``, a title that says something failed is a danger banner (the Failed
        badge's red), any other a warning. ``health_notice`` marks a general problem that Home's
        Configuration and health carries, so Library and Review leave it out (0.8.61).
        """

        display_title = title
        if not actions and (refusal := recovery_refusal(message)):
            control, summary = refusal
            display_title = msg.RECOVERY_FULL()
            message = summary + "\n" + message
            actions = (
                BannerAction(
                    msg.RECOVERY_LIMIT_LINK(),
                    lambda: self._window._open_documented_setting("safety", control),
                ),
                BannerAction(
                    msg.RECOVERY_USAGE_LINK(),
                    lambda: self._window._open_documented_setting("safety", "backupUsageStatus"),
                ),
            )
        return self.show(
            BannerSpec(
                key=key or f"problem:{title}",
                tone=tone or ("danger" if "failed" in title.casefold() else "warning"),
                title=display_title,
                text=message,
                actions=actions,
                state=str(next(self._serial)),
                name=name,
                health_notice=health_notice,
            )
        )

    def success(self, title: str, detail: str = "") -> None:
        """A finished job: a completion message (the window's shell), never a banner."""

        shell = getattr(self._window, "shell", None)
        if shell is not None and not self._shut_down:
            shell.announce(title, detail)

    def notice(
        self, title: str, message: str, *, warning: bool, health_notice: bool = False
    ) -> Banner | None:
        """``MainWindow.show_startup_notice``: a warning is a banner, the rest a completion
        message. ``health_notice``: the database's own state at startup (a restore or making the
        database smaller that needs attention), which Home carries (0.8.61)."""

        if warning:
            return self.problem(
                title,
                message,
                key=f"notice:{title}",
                name="startupNoticeBanner",
                health_notice=health_notice,
            )
        self.success(title, message)
        return None

    # The writer lease ----------------------------------------------------------------------------

    def follow_writer(
        self,
        writer: _Writer | None,
        offer: WriterOffer,
        *,
        taking_over: bool = False,
        progress: str = "",
        server_connected: bool = False,
        server_refusal: str = "",
        handing_over: bool = False,
    ) -> None:
        """Show, update or remove the read-only banner for the writer's current state.

        ``handing_over`` (0.8.59): this window is handing writing to the automation server; its
        progress window says so, and the read-only banner waits until the hand-over has ended.
        """

        state = "ready" if writer is None else writer.state
        blocked = state in {"read_only", "recovery_failed"} and not handing_over
        if blocked and not self._writer_blocked:
            self._writer_epoch += 1  # the lease was lost (or never held): a new dismissal state
            self._writer_refusal = None
        self._writer_blocked = blocked
        if not blocked or writer is None:
            self._writer_shown = None
            self._writer_refusal = None
            if server_refusal and state == "ready" and not handing_over:
                self.show(
                    BannerSpec(
                        key=WRITER_KEY,
                        tone="warning",
                        title="This window keeps writing",
                        text=server_refusal,
                        state="waiting-server-version",
                        name="writerVersionNotice",
                        icon="lock",
                    )
                )
            else:
                self.area.remove(WRITER_KEY)
            return
        if self._writer_shown is not None and self._writer_shown[1] is not offer:
            # A previous refusal might name a different writer or an obsolete action.
            self._writer_refusal = None
        self._writer_shown = (
            writer,
            offer,
            taking_over,
            progress,
            server_connected,
            server_refusal,
        )
        if state == "recovery_failed":
            error = writer.recovery_error or "error"
            self.show(
                BannerSpec(
                    key=WRITER_KEY,
                    tone="danger",
                    title="Read-only: startup recovery failed",
                    text=msg.WINDOW_CHECK_FAILED(error=error),
                    state=f"recovery-failed-{self._writer_epoch}",
                    name="readOnlyStartupNotice",
                    icon="lock",
                )
            )
            return
        record = getattr(writer, "holder_record", None)
        title = read_only_title(record if isinstance(record, LeaseHolder) else None)
        details = read_only_details(writer.holder)
        # 0.8.x (unreleased; part Y): the newest refusal is the first paragraph (one banner, not
        # a second "Change refused" one); the holder's process, id and computer are details.
        refusal = self._writer_refusal
        compact = compact_refusal(refusal) if refusal else ""
        message = (
            f"{compact}\n\n"
            + (f"{refusal} " if compact != refusal else "")
            + f"{READ_ONLY_SUMMARY} {details}"
            if refusal
            else f"{READ_ONLY_SUMMARY}\n\n{details}"
        )
        if offer in (WriterOffer.HELPER, WriterOffer.WINDOW):
            title = msg.WRITER_READ_ONLY()
        if not refusal and offer is not WriterOffer.TAKE_OVER:
            message = f"{read_only_reason(offer=offer)}\n\n{READ_ONLY_SUMMARY} {details}"
        if server_refusal and not taking_over:
            title = "Read-only · update the desktop and server"
            message = f"{server_refusal}\n\n{details}"
        elif server_connected and not taking_over:
            title = SERVER_MODE_LABEL
            message = msg.WINDOW_SERVER() + "\n\n" + details
            if refusal:
                message = f"{refusal}\n\n{message}"
        actions: tuple[BannerAction, ...] = ()
        if taking_over:
            text = f"Taking over writing: {progress or 'working'}.\n\n{details}"
            actions = (
                BannerAction(
                    STOP_TAKEOVER_LABEL,
                    self._window.stop_writer_takeover,
                    name="readOnlyStopTakeoverButton",
                    tooltip="Stop waiting; the window stays read-only and the server keeps "
                    "draining.",
                ),
            )
        else:
            text = message
            if offer is WriterOffer.TAKE_OVER:
                actions = (
                    BannerAction(
                        msg.SETTINGS_ACTION_TAKE_OVER(),
                        self._window.take_over_writing,
                        name="readOnlyTakeOverButton",
                        tooltip="Ask the background server that holds the database writer "
                        "lease to drain and exit, then take the lease (asks for confirmation "
                        "first).",
                    ),
                )
            elif offer is WriterOffer.CHECK:
                actions = (
                    BannerAction(
                        msg.WRITER_CHECK_SERVER(),
                        self._window.writer_lease_controller.check_writer_server,
                        name="readOnlyCheckServerButton",
                        tooltip=msg.WRITER_CHECK_HINT(),
                    ),
                )
        self.show(
            BannerSpec(
                key=WRITER_KEY,
                # 0.8.17: a warning (the Blocked badge's red edge).
                tone="warning",
                title=title,
                text=text,
                actions=actions,
                # A refusal shows the banner again even after a dismissal.
                state=f"read-only-{self._writer_epoch}-{self._writer_refusals}-{offer.name}"
                + ("-server" if server_connected else "")
                + ("-version" if server_refusal else ""),
                name="readOnlyStartupNotice",
                icon="lock",
            )
        )

    def show_writer_again(self) -> None:
        """Forget a dismissal of the read-only banner (the startup's explicit notice)."""

        self.area.forget(WRITER_KEY)

    def write_refused(self, message: str) -> Banner | None:
        """A change the writer lease refused (from any job, at any time).

        0.8.x (unreleased; part Y): while the read-only banner shows, the refusal is folded into
        it (its first paragraph, updated by each refusal) instead of a second banner; otherwise
        it is its own "Change refused" banner."""

        shown = self._writer_shown
        if self._writer_blocked and shown is not None and not self._shut_down:
            writer, offer, taking_over, progress, server_connected, server_refusal = shown
            # Version guidance belongs only to the lease that produced it.
            self._writer_refusal = None if server_refusal else message
            self._writer_refusals += 1
            self.area.remove(WRITE_REFUSED_KEY)
            self.follow_writer(
                writer,
                offer,
                taking_over=taking_over,
                progress=progress,
                server_connected=server_connected,
                server_refusal=server_refusal,
            )
            return self.area.banner(WRITER_KEY)
        return self.problem(
            "Change refused", message, key=WRITE_REFUSED_KEY, name="databaseWriteRefusedBanner"
        )

    def takeover_notice(
        self,
        title: str,
        message: str,
        *,
        warning: bool,
        name: str = "writerTakeoverNotice",
        cancel_drain: Callable[[], None] | None = None,
        cancel_drain_label: str = "",
    ) -> Banner | None:
        """How a take-over (or a drain cancellation) ended when it left the window read-only."""

        actions: tuple[BannerAction, ...] = ()
        if cancel_drain is not None:
            actions = (
                BannerAction(
                    cancel_drain_label,
                    cancel_drain,
                    name="writerTakeoverCancelDrainButton",
                    dismisses=True,
                ),
            )
        key = DRAIN_CANCEL_KEY if name == "drainCancelNotice" else TAKEOVER_KEY
        return self.problem(
            title,
            message,
            tone="warning" if warning else "info",
            key=key,
            name=name,
            actions=actions,
        )

    # The cache volume --------------------------------------------------------------------------

    def cache_space(self, free_percent: float, *, alert: bool) -> Banner | None:
        """A measured free share of the cache volume. ``alert`` (the desktop's start) begins
        following it; until then nothing is shown."""

        if alert and not self._cache_following and not self._shut_down:
            self._cache_following = True
            if self._free_percent is not None:
                self._space_timer.start()
        if not self._cache_following:
            return None
        window = self._window
        warning, danger = cache_space_thresholds(getattr(window, "_user_settings", None))
        step = cache_space_step(free_percent, warning, danger)
        if step is None:
            self.area.remove(CACHE_SPACE_KEY)
            return None
        used = 100.0 - free_percent
        return self.show(
            BannerSpec(
                key=CACHE_SPACE_KEY,
                tone="danger" if free_percent < danger else "warning",
                title="The cache volume is nearly full",
                text=(
                    f"The cache volume is {used:.1f}% used and only {free_percent:.1f}% free. "
                    "Reduce cache retention or free disk space before running more provider and "
                    "artwork operations."
                ),
                actions=(
                    BannerAction(
                        "Open cache settings",
                        lambda: window._open_documented_setting("library", "cacheTtlDaysComboBox"),
                        name="cacheSpaceRetentionButton",
                        tooltip="Library and scanning keeps provider answers for the chosen time. "
                        "A shorter time prunes older cache data after Save.",
                    ),
                    BannerAction(
                        "Show disk space",
                        lambda: window._open_documented_setting(
                            "library", "diskFreePercentIndicator"
                        ),
                        name="cacheSpaceDiskButton",
                        tooltip="Library and scanning shows cache space and the "
                        "free space on its volume.",
                    ),
                ),
                state=f"below-{step:g}",
                name="cacheSpaceBanner",
                health_notice=True,
            )
        )

    def check_free_space(self) -> None:
        """The timer's check: one volume query, then the banner follows it."""

        measure = self._free_percent
        if measure is None or self._shut_down or not self._cache_following:
            return
        try:
            free = measure()
        except OSError:
            return
        if free is not None:
            self.cache_space(free, alert=False)

    @property
    def following_cache_space(self) -> bool:
        return self._cache_following

    @property
    def space_timer(self) -> QTimer:
        return self._space_timer

    # Startup ----------------------------------------------------------------------------------

    def crash_report(self) -> Banner | None:
        window = self._window
        return self.show(
            BannerSpec(
                key=CRASH_REPORT_KEY,
                tone="info",
                title="A crash report from an earlier session is available",
                text="It is privacy-filtered and stays on this computer. Files were not changed "
                "during startup.",
                actions=(
                    BannerAction(
                        "Show crash report",
                        lambda: window._open_documented_setting(
                            "appearance", "exportCrashReportButton"
                        ),
                        name="crashReportBannerButton",
                        tooltip="Settings > Updates and diagnostics: export or clear it.",
                    ),
                ),
                state="crash-report",
                name="crashReportBanner",
                health_notice=True,
            )
        )

    def recovery_attention(
        self,
        report: RecoveryAttentionReport,
        open_activity: Callable[[], None],
        check_and_resolve: Callable[[], None] | None = None,
    ) -> Banner | None:
        """Transactions found needing attention (startup, after the background inspection).

        0.8.61: it names the files in plain words (``ui/recovery_notice``) and its first action
        is **Check and resolve** (``ui/recovery_check_dialog``), which Home's Configuration and
        health offers too; **Open in Activity** shows the recovery list.
        """

        self._recovery_actions = (open_activity, check_and_resolve)
        return self.show(_recovery_spec(report, open_activity, check_and_resolve))

    def refresh_recovery_attention(self, report: RecoveryAttentionReport) -> None:
        """0.8.61: the recovery list was read again: an open notice follows it, and goes when
        nothing needs attention any more (a notice the user dismissed stays away)."""

        if self.banner(RECOVERY_KEY) is None or self._recovery_actions is None:
            return
        if report.total <= 0:
            self.area.remove(RECOVERY_KEY)
            return
        open_activity, check_and_resolve = self._recovery_actions
        self.show(_recovery_spec(report, open_activity, check_and_resolve))

    # Repairs whose cleanup waits (0.8.64) ------------------------------------------------------

    def repair_cleanup(
        self,
        count: int,
        try_again: Callable[[], None],
        keep_copies: Callable[[], None],
    ) -> Banner | None:
        """Final frame repairs whose cleanup waits (``ui/repair_cleanup_controller``): the
        repaired file could not be checked (it could not be read, or it changed after the
        repair), so both copies of the original are kept.
        **Try again now** runs the cleanup; **Keep both copies** stops the retries and keeps
        both. With none waiting, the notice goes."""

        if count <= 0:
            self.area.remove(REPAIR_CLEANUP_KEY)
            return None
        one = count == 1
        files = "A repaired file" if one else f"{count:,} repaired files"
        return self.show(
            BannerSpec(
                key=REPAIR_CLEANUP_KEY,
                tone="warning",
                title="A repair's cleanup is waiting" if one else "Repair cleanups are waiting",
                text=(
                    f"{files} could not be checked: {'it' if one else 'they'} could not be read, "
                    "or changed after the repair. So both copies of the original are kept: the "
                    "backup, and the copy beside the file. BeatNeat tries again at each start."
                ),
                actions=(
                    BannerAction(
                        msg.HOME_TRY_NOW(),
                        try_again,
                        name="repairCleanupRetryButton",
                        tooltip=(
                            "Read the repaired files again now. When one can be read and checked, "
                            "its copies are released as usual."
                        ),
                    ),
                    BannerAction(
                        msg.RECOVERY_KEEP_BOTH(),
                        keep_copies,
                        name="repairCleanupKeepButton",
                        tooltip=(
                            "Stop trying, and keep both copies of each original as they are. "
                            "Nothing is deleted."
                        ),
                    ),
                ),
                state=str(count),
                name="repairCleanupBanner",
            )
        )

    # Rejected provider keys ----------------------------------------------------------------------

    def follow_provider_credentials(
        self, read: Callable[[], Mapping[str, Any]] | None = None
    ) -> None:
        """Show the rejected provider keys now and every ``PROVIDER_KEY_CHECK_MS`` while the
        window is open (the desktop's start; 0.8.x unreleased). ``read`` gives
        ``system.status``'s ``provider_credentials`` (default: this process and the stored
        record, so a rejection the server saw shows here too)."""

        if self._shut_down:
            return
        self._key_reader = read or self._read_provider_credentials
        self.check_provider_credentials()
        self._key_timer.start()

    def _read_provider_credentials(self) -> Mapping[str, Any]:
        from beatneat.application.provider_runtime import (
            TransactionalProviderCache,
            deezer_silence,
        )
        from beatneat.providers.acoustid import acoustid_user_key_status
        from beatneat.providers.credential_health import CREDENTIALS

        factory = getattr(self._window, "_session_factory", None)
        snapshot = CREDENTIALS.snapshot(
            cache=None if factory is None else TransactionalProviderCache(factory)
        )
        snapshot["acoustid_user_key"] = acoustid_user_key_status()
        silence = None if factory is None else deezer_silence(factory)
        snapshot["deezer_silent_since"] = None if silence is None else silence.since
        if getattr(self._window, "_defer_startup_work", False):
            snapshot["availability"] = read_credential_availability(self._window._user_settings)
        return snapshot

    def refresh_provider_credentials(self) -> None:
        """After storing a key, replace any status read that started before the write."""
        if self._key_runner is not None and self._key_runner.busy:
            self._key_runner.discard()
            self._key_refresh_pending = True
            return
        self.check_provider_credentials()

    def _provider_credentials_busy_changed(self, busy: bool) -> None:
        if not busy and self._key_refresh_pending:
            self._key_refresh_pending = False
            self.check_provider_credentials()

    def check_provider_credentials(self) -> None:
        """The timer's check: the banners follow what ``follow_provider_credentials`` reads."""

        reader = self._key_reader
        if reader is None or self._shut_down:
            return
        if getattr(self._window, "_defer_startup_work", False) and isinstance(
            self._window, QObject
        ):
            runner = self._key_runner
            if runner is None:
                runner = self._key_runner = TaskRunner(self._window)
                runner.succeeded.connect(self._on_provider_credentials_read)
                runner.busy_changed.connect(self._provider_credentials_busy_changed)
            if not runner.busy:  # a check running answers for this one
                runner.start("provider_credentials", lambda _progress: reader())
            return
        try:
            snapshot = reader()
        except Exception:  # a banner never fails the window; the next check tries again
            return
        self.provider_credentials(snapshot)

    def _on_provider_credentials_read(self, _phase: str, result: object) -> None:
        # A check that failed shows nothing; the next one tries again (as on the GUI thread).
        if not self._shut_down and self._key_reader is not None and isinstance(result, Mapping):
            self.provider_credentials(result)

    def provider_credentials(self, snapshot: Mapping[str, Any]) -> tuple[Banner, ...]:
        """One warning banner per provider whose key was rejected, with the button to its key's
        setting; a provider whose key works again loses its banner. Dismissed, a banner stays
        away until the provider rejects a key again."""

        window = self._window
        user_key = snapshot.get("acoustid_user_key")
        if isinstance(user_key, Mapping) and hasattr(window, "settings_controls"):
            state = user_key.get("state")
            if state in ("set", "missing"):
                controls = window.settings_controls
                detail = str(user_key.get("message", ""))
                controls.acoustid_user_key_status.set_available(state == "set", detail)
                controls.refresh_acoustid_key_choices()
        if "deezer_silent_since" in snapshot and hasattr(window, "settings_controls"):
            window.settings_controls.show_deezer_silence(snapshot["deezer_silent_since"])
        shown: list[Banner] = []
        rejected: dict[str, object] = {}
        for item in snapshot.get("rejected") or ():
            provider = str(item.get("provider") or "")
            place = _PROVIDER_KEY_SETTINGS.get(provider)
            if place is None:
                continue
            rejected[provider] = item.get("provider_code")
            label = str(item.get("label") or provider)
            reason = str(item.get("reason") or "the key was refused")
            setting = str(item.get("setting") or "Settings")
            group, control, words = place
            title = f"{label} rejected its key"
            text = (
                f"{label} refused the stored key: {reason}. Its lookups are paused "
                "instead of failing every file. Store a new key in "
                f"{setting}; the files it refused are looked up again by the next "
                "processing once the key works."
            )
            if provider == "acoustid":
                code = item.get("provider_code")
                if code == 6:
                    control = "storeAcoustidUserKeyButton"
                # 0.8.61: AcoustID names which of its two keys it refused, and the status line
                # names the most common mix-up (or says the two stored keys are the same key).
                title = acoustid_rejection_title(code if isinstance(code, int) else None)
                message = str(item.get("message") or "").strip()
                if message:
                    text = (
                        f"{message} The files it refused are looked up again by the next "
                        "processing once the key works."
                    )
            banner = self.show(
                BannerSpec(
                    key=PROVIDER_KEY_PREFIX + provider,
                    tone="warning",
                    title=title,
                    text=text,
                    actions=(
                        BannerAction(
                            words,
                            _settings_opener(window, group, control),
                            name=f"{provider}KeyRejectedSettingsButton",
                            tooltip=setting,
                        ),
                    ),
                    state=str(item.get("since") or reason),
                    name="providerKeyRejectedBanner",
                    icon="",
                    health_notice=True,
                )
            )
            if banner is not None:
                shown.append(banner)
        for provider in _PROVIDER_KEY_SETTINGS:
            if provider not in rejected:
                self.area.remove(PROVIDER_KEY_PREFIX + provider)
        if hasattr(window, "settings_workspace"):
            availability = snapshot.get("availability")
            if isinstance(availability, Mapping):
                window.settings_controls.show_credential_availability(availability)
            groups = window.settings_controls.show_credential_rejections(rejected)
            for group in ("identification", "plex"):
                window.settings_workspace.set_credential_attention(group, group in groups)
        return tuple(shown)

    # The library coverage check ----------------------------------------------------------------

    def coverage_audit(
        self, result: Mapping[str, Any], scan: Callable[[Sequence[Mapping[str, Any]]], None]
    ) -> str:
        """A finished coverage check: its findings as a banner (``ask_coverage_audit``'s place).

        Scan these folders starts the scan it proposes; Show details opens the counts by
        extension and folder. Nothing missing is a completion message. Returns "close": the
        banner's action starts the scan itself.
        """

        summary = str(result.get("summary") or "")
        steps = list(result.get("next_steps") or [])
        if not steps:
            self.area.remove(COVERAGE_KEY)
            self.success("Coverage check finished", summary)
            return "close"
        note = str(steps[0].get("note") or "") or "Scan the folders that hold them?"
        details = coverage_audit_details(result)
        window = self._window
        self.problem(
            "Library coverage check: files are missing",
            f"{summary}\n\n{note}" if summary else note,
            key=COVERAGE_KEY,
            name="libraryCoverageAuditBanner",
            actions=(
                BannerAction(
                    "Scan these folders",
                    lambda: scan(steps),
                    name="libraryCoverageScanButton",
                    dismisses=True,
                ),
                BannerAction(
                    "Show details…",
                    lambda: _show_details(window, "Library coverage", summary, details),
                    name="libraryCoverageDetailsButton",
                ),
            ),
        )
        return "close"

    # Give back lost approvals -----------------------------------------------------------------

    def rolled_back_approvals(
        self, notice: Mapping[str, Any], open_tool: Callable[[], None]
    ) -> Banner | None:
        """0.8.63: a one-line notice (not a failure) when the journal shows approvals a failed
        Apply marked as used although it put the files back; **Show the files…** opens Tools >
        Give back lost approvals. Home's Configuration and health carries it too.
        No count: the banner goes."""

        count = int(notice.get("count") or 0)
        if count <= 0:
            self.area.remove(ROLLED_BACK_APPROVALS_KEY)
            return None
        return self.show(
            BannerSpec(
                key=ROLLED_BACK_APPROVALS_KEY,
                tone="info",
                title=str(notice.get("title") or "Give back lost approvals"),
                text=str(notice.get("text") or ""),
                actions=(
                    BannerAction(
                        "Show the files…",
                        open_tool,
                        name="rolledBackApprovalsShowButton",
                        tooltip="Open Tools > Give back lost approvals",
                        dismisses=True,
                    ),
                ),
                state=str(count),
                name="rolledBackApprovalsBanner",
                health_notice=True,
            )
        )

    # Lifetime ---------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """The window is closing (or deleted): stop the timer and remove every banner."""

        self._shut_down = True
        self._space_timer.stop()
        self._key_timer.stop()
        self._key_reader = None
        if self._key_runner is not None:
            self._key_runner.discard()
        self.area.shutdown()


def _settings_opener(window: Any, group: str, control: str) -> Callable[[], None]:
    """Open Settings on ``group`` with ``control`` focused (a banner action)."""

    def open_setting() -> None:
        window._open_documented_setting(group, control)

    return open_setting


def _show_details(parent: Any, title: str, summary: str, details: str) -> None:
    """The coverage check's details, opened by the banner's own button (the user's click)."""

    box = show_notice("box", QMessageBox.Icon.Information, title, summary or title, parent=parent)
    box.setObjectName("libraryCoverageAuditDetails")
    box.setDetailedText(details)
    box.setStandardButtons(QMessageBox.StandardButton.Close)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.setModal(False)
    box.open()


__all__ = [
    "CACHE_SPACE_CHECK_MS",
    "CACHE_SPACE_LADDER",
    "CACHE_SPACE_STEPS",
    "DEFAULT_DANGER_PERCENT",
    "DEFAULT_WARNING_PERCENT",
    "WindowBanners",
    "cache_space_step",
    "cache_space_steps",
    "cache_space_thresholds",
]
