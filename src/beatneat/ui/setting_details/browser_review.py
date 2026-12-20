"""The details of Review in a browser's settings (0.8.62, T0913)."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_LOCAL = (
    " It is this computer's own setting: a settings profile never carries it, and importing one "
    "keeps this computer's value."
)

DETAILS: dict[str, SettingDetails] = {
    "browser_review_mode": SettingDetails(
        decides=(
            "Whether the automation API server also serves Review to a browser on this "
            "computer, on its own local address, and what that page may do. The browser signs "
            "in with a one-time link that Open Review in a browser makes; it never receives "
            "the API token. The server reads this when it starts; a change ends every browser "
            "session at once." + _LOCAL
        ),
        options=(
            choice("off", "Off", "No browser page: the server opens no Review address."),
            choice(
                "view_only",
                "View only",
                "A browser can read the queue, filter and search it, read each Proposal and "
                "Why this proposal, Skip proposals in its own list, and follow the server's "
                "jobs. It records no decision.",
            ),
            choice(
                "decisions",
                "Allow Review decisions",
                "Also Approve, Keep as is and Undo decision, one proposal at a time or up to "
                "50 selected together. Each decision is checked against the proposal as the "
                "browser showed it; one that changed meanwhile records nothing.",
            ),
        ),
        default="Off: nothing listens until you choose to read Review in a browser.",
        interactions=(
            "Needs the automation API server; restart it after turning this on. Decisions go "
            "through the same checks and writer as this window's: while this window or another "
            "process writes, the browser reads only. Control jobs from browser Review needs "
            "Allow Review decisions. Apply files from browser Review is a separate option."
        ),
        when_to_change=(
            "Turn it on to review from a browser on this computer, for example on a second "
            "screen. Choose View only to read without deciding."
        ),
        safety=(
            "The page answers only this computer's own loopback address, refuses requests "
            "from other websites. A browser session can be signed out "
            "from its page or all together from the automation server."
        ),
        example=(
            "With Allow Review decisions on, A in the browser approves the selected proposal; "
            "Apply in this window writes it."
        ),
    ),
    "browser_review_port": SettingDetails(
        decides=(
            "The local port the automation API server serves Review in a browser on, on this "
            "computer's IPv4 loopback address and, where available, its IPv6 one. It is read "
            "when the server starts." + _LOCAL
        ),
        options=(
            level("8767", "The default port, beside the automation API's 8765."),
            level(
                "Another port from 1024 to 65535",
                "Review listens on that port instead. When another program uses it, the "
                "automation server starts without Review and says so.",
            ),
        ),
        default="8767, beside the automation API's 8765 and the MCP server's 8766.",
        interactions=(
            "Used only while Review in a browser is on. Restart the automation server after "
            "changing it; a sign-in link names the port."
        ),
        when_to_change="Change it only when another program needs 8767.",
        safety=("Only this computer can reach the port: it is never opened on a network address."),
        example=("With 8770, Open Review in a browser opens an address ending in :8770/review."),
    ),
    "browser_review_session_hours": SettingDetails(
        decides=(
            "Every sign-in ends this many hours after its one-time link opened it, whether the "
            "page is busy or not. Open Review in a browser from BeatNeat again to go on; "
            "decisions already recorded stay." + _LOCAL
        ),
        options=(
            level("12 hours", "The longest session: a whole review day."),
            level("1 to 11 hours", "The session ends this long after it began."),
        ),
        default="12 hours: a long review day without signing in again.",
        interactions=(
            "Browser idle limit can end a session sooner. Shortening this ends longer sessions "
            "at their next request; lengthening it applies to new sessions."
        ),
        when_to_change="Shorten it on a computer other people use.",
        safety="An ended session can neither read nor decide anything.",
        example="With 4 hours, a browser opened at 9:00 asks to be opened again at 13:00.",
    ),
    "browser_review_idle_minutes": SettingDetails(
        decides=(
            "A session that makes no request of its own for this many minutes is ended, and the "
            "page asks for a new sign-in from BeatNeat. Reading, filtering and deciding "
            "count as use; an open page that only follows updates or jobs does not." + _LOCAL
        ),
        options=(
            level("120 minutes", "The default: a long break ends the session."),
            level("5 to 720 minutes", "The session ends after this long without use."),
        ),
        default="120 minutes: a lunch break ends the session, a short pause does not.",
        interactions=(
            "Never longer than Browser session length. Shortening it takes effect at the next "
            "request."
        ),
        when_to_change="Shorten it when the browser may be left open unattended.",
        safety="An idle session ends on the server, not only in the page.",
        example="With 30 minutes, a browser left over lunch is signed out when you return.",
    ),
    "browser_review_job_controls": SettingDetails(
        decides=(
            "On, each job the automation server lists in the browser gets the buttons its run "
            "offers at that moment, those that change files included. Without it the page "
            "shows the jobs and their progress only." + _LOCAL
        ),
        options=(
            on(
                "Pause stops at the job's next safe point and keeps its progress, also across "
                "a restart, so Continue carries on where it stopped. Cancel asks first and "
                "discards the job's progress; what it already wrote stays, with Undo. Continue "
                "never renews a confirmation: a job that needs a new preview or confirmation "
                "says to continue it in this window.",
            ),
            off("The jobs and their progress are shown; their controls are not."),
        ),
        default="Off: jobs are controlled from this window unless you choose otherwise.",
        interactions=(
            "Needs Allow Review decisions. Turning it on takes effect at the next sign-in; "
            "turning it off ends every browser session at once, so a page opened before never "
            "controls a job again."
        ),
        when_to_change="Turn it on to pause, continue or cancel long jobs from the browser.",
        safety=(
            "No job starts from the browser and no confirmation is given there; the same safe "
            "points and gates apply as in this window."
        ),
        example=(
            "A long audit can be paused from the browser and continued later; a paused Full "
            "Auto run is continued in this window."
        ),
    ),
    "browser_review_single_key_shortcuts": SettingDetails(
        decides=(
            "Whether single letters act in browser Review: A Approve, K Keep as is (or "
            "Previous, as the Review K key setting says), S Skip, P Previous, J Next and U "
            "Undo decision." + _LOCAL
        ),
        options=(
            on(
                "The keys work while Review has the focus, never while you type in a field "
                "or a dialog is open, and a held key decides only once.",
            ),
            off("Only the visible buttons act; they stay the same."),
        ),
        default="On, like this window's Review keys, which use the same letters.",
        interactions="The Review K key setting decides what K does here too.",
        when_to_change="Turn it off if letters reach the page by accident.",
        safety="A key never confirms an Apply. Select Confirm and apply on the exact preview.",
        example="With it on, S skips the selected proposal and selects the next one.",
    ),
    "browser_review_cover_thumbnails": SettingDetails(
        decides=(
            "Each opened proposal can carry a scaled-down copy of its file's embedded picture, "
            "made by the automation server when the proposal opens; nothing is fetched from "
            "the internet and no folder image is read." + _LOCAL
        ),
        options=(
            on(
                "A small copy is made when the proposal is opened; the file must still be "
                "the one the Library knows. Nothing is fetched from the internet.",
            ),
            off("The proposal says only whether the file has a cover."),
        ),
        default="On: the cover helps recognise an album at a glance.",
        interactions="Needs a signed-in browser session; nothing is cached on disk.",
        when_to_change="Turn it off to keep covers off the browser page.",
        safety="The file is only read, never changed, and the small copy is not saved.",
        example="A proposal for a file with an embedded cover shows that cover beside it.",
    ),
    "browser_review_apply_enabled": SettingDetails(
        decides=(
            "On, a session opened after the change gets Preview Apply in its Approved queue: "
            "up to 256 chosen tracks, each written by the automation server's one writer after "
            "a check in BeatNeat and a separate confirmation. Off, every write stays in the "
            "desktop." + _LOCAL
        ),
        options=(
            on("Apply up to 256 selected approved tracks after an exact preview and confirmation."),
            off("Apply files from the desktop."),
        ),
        default="Off. Browser Review can still use the permissions you give it.",
        interactions=(
            "Needs Allow Review decisions and a method under Browser Apply verification. "
            "Open a new browser session after turning this on."
        ),
        when_to_change="Turn it on when you want to finish approved Review work in the browser.",
        safety=(
            "Turning it off revokes unused permission immediately. A write keeps its backup "
            "and verification. Desktop Activity supplies Undo."
        ),
        example="Open an approved track, preview its changes, then confirm the exact Apply.",
    ),
    "browser_review_apply_verification": SettingDetails(
        decides=(
            "Before the page shows Confirm and apply, BeatNeat checks on this computer that "
            "you are there: with Windows Hello, with a click in the desktop window, not at all, "
            "or it refuses the request so files are applied in the desktop only." + _LOCAL
        ),
        options=(
            choice(
                "hello",
                "Windows Hello",
                "Verify in the desktop with Windows Hello. If unavailable, apply in the desktop.",
            ),
            choice(
                "desktop",
                "Confirm in the desktop window",
                "Approve this browser preview from the open BeatNeat desktop window.",
            ),
            choice("disabled", "No Apply from the browser", "Apply files from the desktop."),
            choice(
                "no_check",
                "No check",
                "After you accept the risk in desktop Settings, skip verification in the desktop.",
            ),
        ),
        default="Windows Hello. You still preview and confirm in the browser.",
        interactions="Used only when Apply files from browser Review is on.",
        when_to_change="Change it when you need another verification method on this computer.",
        safety=(
            "With No check, anything running as you on this computer, including a browser "
            "extension, could apply approved changes. Confirm the risk in desktop Settings."
        ),
        example="Windows Hello verifies one preview. Select Confirm and apply in the browser next.",
    ),
    "browser_review_apply_preview_minutes": SettingDetails(
        decides=(
            "A preview expires this many minutes after it is ready; Confirm and apply is then "
            "refused and a new preview of the same tracks is needed, so nothing is written from "
            "a plan that sat unread." + _LOCAL
        ),
        options=(
            level("30 minutes", "The default time to review the exact changes."),
            level("1 to 720 minutes", "Choose how long to leave the preview available."),
        ),
        default="30 minutes: time to read a large selection's exact changes.",
        interactions="The verification window or the browser session can end it sooner.",
        when_to_change="Allow more time if you need to read a larger selection.",
        safety="An expired preview requires a new one before you can apply files.",
        example="A preview ready at 10:00 expires by 10:30 with the default.",
    ),
    "browser_review_apply_verified_minutes": SettingDetails(
        decides=(
            "Once BeatNeat's check succeeds, Confirm and apply must be pressed within this "
            "many minutes, and never after the preview's own deadline; later, the check is "
            "asked for again." + _LOCAL
        ),
        options=(
            level("15 minutes", "The default time to return to the tab and confirm."),
            level("1 to 720 minutes", "Choose how long verification remains valid."),
        ),
        default="15 minutes, and never past the preview's own deadline.",
        interactions=(
            "The original preview's deadline still applies. With No check, the window starts "
            "when you prepare to confirm in the browser."
        ),
        when_to_change="Shorten it on a computer you sometimes leave unattended.",
        safety="Verification authorizes only the originating tab's exact preview, once.",
        example="With five minutes left on the preview, verification lasts at most five minutes.",
    ),
    "browser_review_full_paths": SettingDetails(
        decides=(
            "Off, each file is named by its Library folder's name and the path inside it, so "
            "drive letters, user names and share names stay off the page; on, the page gets "
            "every file's complete location, Apply's confirmation included." + _LOCAL
        ),
        options=(
            on("The whole path of each file is shown."),
            off("Files are named below their Library folder (Artist\\Album\\01 Song.mp3)."),
        ),
        default="Off: shorter names, and the Library's location stays off the page.",
        interactions="Paths never appear in the page's addresses either way.",
        when_to_change="Turn it on when two Library folders hold files of the same names.",
        safety="It changes only what the page shows; no file or setting changes.",
        example="Off shows Artist\\Album\\01 Song.mp3; on shows the drive and every folder.",
    ),
}
