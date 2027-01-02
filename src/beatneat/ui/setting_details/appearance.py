"""Explanations of Settings > Appearance & diagnostics.

The theme, the Text size, the Row height, reduced motion, the local diagnostic log, the
update-check schedule, the releases a check reports and the optional GitHub token of the update
checks.
"""

from __future__ import annotations

from beatneat.ui import messages_pages as words
from beatneat.ui.setting_details.model import SettingDetails, SettingOption, choice, level, off, on

_HOME_SAFETY = (
    "This changes the dashboard only. File writes keep their existing previews and confirmations."
)


def menu_details(*, display: bool = False) -> SettingDetails:
    from beatneat.messages import Message
    from beatneat.ui import messages_settings as menu

    def text(message: Message) -> str:
        return message() if display else message.text

    return SettingDetails(
        decides=text(menu.MENU_DECIDES),
        options=(
            choice("fit_window", text(menu.MENU_FIT), text(menu.MENU_FIT_EFFECT)),
            choice("wide", text(menu.MENU_WIDE), text(menu.MENU_WIDE_EFFECT)),
            choice("narrow", text(menu.MENU_NARROW), text(menu.MENU_NARROW_EFFECT)),
        ),
        default=text(menu.MENU_DEFAULT),
        example=text(menu.MENU_EXAMPLE),
        interactions=text(menu.MENU_INTERACTIONS),
        when_to_change=text(menu.MENU_WHEN),
        safety=text(menu.MENU_SAFETY),
    )


def batch_details(*, display: bool = False) -> SettingDetails:
    from beatneat.messages import Message
    from beatneat.ui import messages_settings as batches

    def text(message: Message) -> str:
        return message() if display else message.text

    return SettingDetails(
        decides=text(batches.PREVIEW_NOTE),
        options=(on(text(batches.BATCH_ON)), off(text(batches.BATCH_OFF))),
        default=text(batches.BATCH_DEFAULT),
        example=text(batches.BATCH_EXAMPLE),
        interactions=text(batches.BATCH_OTHERS) + " " + text(batches.BATCH_SCOPE),
        when_to_change=text(batches.BATCH_WHEN),
        safety=text(batches.BATCH_SAFETY),
    )


def log_size_options(*, display: bool = False) -> tuple[SettingOption, ...]:
    return tuple(
        level(label(), effect()) if display else level(label.text, effect.text)
        for label, effect in (
            (words.LOG_SMALL_LIMIT, words.LOG_SMALL_EFFECT),
            (words.LOG_LARGE_LIMIT, words.LOG_LARGE_EFFECT),
        )
    )


DETAILS: dict[str, SettingDetails] = {
    "home_sections": SettingDetails(
        decides=(
            "Unchecked sections stay hidden until selected again, and checked ones follow the "
            "list from top to bottom; by default every one is on, with Running and next last."
        ),
        options=(
            level(
                "Checked sections",
                "Checked sections follow this list. Move a section up or down to reorder it.",
            ),
            level("Unchecked sections", "Unchecked sections are hidden until selected again."),
        ),
        default=(
            "Every section is on. Recent activity follows Your decisions, and Running and next "
            "comes last."
        ),
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Move the sections you read most often to the top of Home.",
        safety=_HOME_SAFETY,
        example=("Move Recent activity above Library figures to see recent work first on Home."),
        row_only=True,
    ),
    "home_show_approval_pace": SettingDetails(
        decides=(
            "Whether Home shows how long your manual Review decisions usually take, one figure "
            "for decisions made one at a time and one for bulk actions."
        ),
        options=(
            on(
                "Show each figure once it has the number of qualifying decisions or bulk actions "
                "set under Home > Advanced."
            ),
            off("Hide both figures on this computer."),
        ),
        default=(
            "On. The figures appear in Your decisions' footer when there is enough recent history."
        ),
        interactions=(
            "Each figure is a median within one sitting. Approval pace break sets its longest gap. "
            "The one-at-a-time figure leaves bulk actions out. The bulk figure measures the time "
            "before each bulk action and names the usual number of decisions in one. Review's "
            "time left uses both: one at a time, and in bulk once two or more proposals are left. "
            "On Home, the time the proposals to review take at your pace, under To review, uses "
            "the figures shown and hides with them."
        ),
        when_to_change="Turn it off to hide your estimated Review pace.",
        safety="This reads existing decision history and records no new data.",
        example=(
            "Home shows One at a time 6 s each and Bulk 40 s per batch of 25, and under To "
            "review: 214 at your pace: about 21 min one at a time, about 6 min in bulk."
        ),
    ),
    "review_pace_min_decisions": SettingDetails(
        decides=(
            "Only individual manual Review decisions in a sitting count, and their estimate stays "
            "hidden until this minimum is reached, 50 by default; at 25 the figure first appears "
            "after 25."
        ),
        options=(
            level("2-10,000 decisions", "Count only individual manual decisions in a sitting."),
            level("Larger counts", "Wait for more qualifying history before showing an estimate."),
        ),
        default="50 individual decisions must qualify for the estimate to appear.",
        interactions="Uses Approval pace history and Approval pace break under Home > Advanced.",
        when_to_change="Raise the minimum to base the estimate on more decisions.",
        safety="This reads existing decisions and leaves their recorded answers intact.",
        example="With the minimum at 25, the figure first appears after 25 qualifying decisions.",
    ),
    "review_pace_min_bulk_actions": SettingDetails(
        decides=(
            "Until this minimum of qualifying bulk Review actions is reached, 10 by default, no "
            "median gap appears; each action counts once whatever the size of its batch."
        ),
        options=(
            level("1-10,000 actions", "A bulk action counts once regardless of the batch size."),
            level("Larger counts", "Wait for more qualifying bulk actions before estimating."),
        ),
        default="10 bulk actions must qualify before the median gap appears.",
        interactions="Uses Approval pace history and Approval pace break under Home > Advanced.",
        when_to_change="Raise the minimum to base the estimate on more bulk actions.",
        safety="This reads existing batches and leaves their recorded answers intact.",
        example="At 20, the figure waits for 20 bulk actions regardless of each batch size.",
    ),
    "review_pace_break_seconds": SettingDetails(
        decides="How long you can pause between Review actions within one sitting.",
        options=(
            level("1-3,600 seconds", "An equal or shorter gap can contribute to the pace."),
            level("Longer gaps", "The next action starts a new sitting and the break is excluded."),
        ),
        default="A gap of up to 120 seconds counts as part of the same sitting.",
        interactions="The same break rule applies to individual and bulk pace estimates.",
        when_to_change="Use a shorter break if you want long pauses excluded from your pace.",
        safety="The break changes the estimate only and adds no tracking.",
        example="At 60 seconds, a 60-second gap counts and a 61-second gap starts another sitting.",
        row_only=True,
    ),
    "review_pace_window_days": SettingDetails(
        decides=(
            "Qualifying actions older than this many days drop out of both the individual and "
            "bulk figures, so at seven days only last week's sessions count; the default is 30."
        ),
        options=(
            level("1-365 days", "Count qualifying actions made within this many days."),
            level("Longer windows", "Keep older sittings eligible for the estimate."),
        ),
        default="Use the last 30 days of qualifying Review decision history.",
        interactions="Uses the same day window for both individual and bulk actions.",
        when_to_change="Use fewer days to reflect your more recent way of working.",
        safety="This reads the journal and preserves the full history.",
        example="At seven days, last week's qualifying sessions count and older sessions do not.",
        row_only=True,
    ),
    "home_system_refresh_seconds": SettingDetails(
        decides=(
            "At each interval an open Home checks the writer lease and server jobs again, twice a "
            "minute at the default 30 seconds; a shorter interval shows a change sooner."
        ),
        options=(
            level("15-300 seconds", "A shorter interval updates those facts sooner."),
            level("Longer intervals", "Read server runs and the writer lease less often."),
        ),
        default="Every 30 seconds, so Home follows the writer and server runs while open.",
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Use a longer interval to read the server and writer state less often.",
        safety=_HOME_SAFETY,
        example=("Set 30 seconds to have visible Home check for server jobs twice a minute."),
        row_only=True,
    ),
    "home_provider_refresh_minutes": SettingDetails(
        decides=(
            "A newly saved provider health result reaches an open Home at its next refresh, every "
            "5 minutes by default, or at once with the Refresh button."
        ),
        options=(
            level("1-60 minutes", "A shorter interval displays fresh provider health sooner."),
            level("Longer intervals", "Read saved provider health less often."),
        ),
        default="Every 5 minutes while Home is open, using the health last recorded.",
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Use a shorter interval if you want Home to pick up health changes sooner.",
        safety=_HOME_SAFETY,
        example=(
            "Set five minutes. After a Plex health result is saved, visible Home picks it "
            "up at its next five-minute refresh."
        ),
        row_only=True,
    ),
    "home_recovery_warning_percent": SettingDetails(
        decides=(
            "Home shows an alert once cached use reaches this share of an enabled capacity limit, "
            "so a 100 GiB limit at 90 percent alerts at 90 GiB."
        ),
        options=(
            level("1-100%", "Warn when cached use meets this share of an enabled capacity limit."),
            level("Lower percentages", "Show the reminder earlier as the recovery folder fills."),
        ),
        default="85% of an enabled limit, giving you time to check the recovery folder.",
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Set a lower point if you want more notice before the folder is full.",
        safety=_HOME_SAFETY,
        example=(
            "A 100 GiB recovery limit and a 90 percent warning show an alert once cached "
            "use reaches 90 GiB."
        ),
        row_only=True,
    ),
    "home_backup_warning_days": SettingDetails(
        decides=(
            "Home shows a reminder once the recorded backup passes this many days, so with 7 an "
            "eight-day-old backup is flagged while a weekly backup keeps the dashboard clear."
        ),
        options=(
            level("1-365 days", "Warn once a recorded backup is older than this many days."),
            level(
                "Longer intervals", "Allow more days to pass before reminding you about a backup."
            ),
        ),
        default="7 days after a backup, so a weekly backup keeps the dashboard clear.",
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Set a shorter interval before a period of frequent changes.",
        safety=_HOME_SAFETY,
        example=(
            "With seven days selected, a verified database backup that is eight days old "
            "shows a reminder on Home."
        ),
        row_only=True,
    ),
    "home_interrupted_run_days": SettingDetails(
        decides=(
            "An interrupted run stays on Home, with Continue, for this many days after its last "
            "progress and then leaves it, though Activity still offers Continue; the default is "
            "14."
        ),
        options=(
            level(
                "1-365 days",
                "List an interrupted run for this many days after its last progress; after that "
                "it leaves Home.",
            ),
            level("Fewer days", "Older interrupted runs leave Home sooner."),
        ),
        default=(
            "14 days: two weeks to notice a run a closed window or a restart left unfinished."
        ),
        interactions=(
            "Only what Home and the automation status show changes. The run itself is kept, "
            "and Activity lists it with Continue whatever this says. Dismiss on a paused run "
            "that can't be cancelled hides that one run from Home at once."
        ),
        when_to_change=(
            "Shorten it if old interrupted runs crowd Running and next; lengthen it if you "
            "come back to long jobs after a break."
        ),
        safety=(
            "This changes only what Home lists: no run is stopped, continued, removed or "
            "changed, and no file is touched. It stays on this computer and settings profiles "
            "never carry it."
        ),
        example=(
            "With 7 days, a re-audit interrupted by a restart nine days ago is no longer on "
            "Home; Activity still offers Continue."
        ),
    ),
    "home_acoustid_warning_days": SettingDetails(
        decides=(
            "Once no more than this many days remain and no AcoustID user API key has been "
            "configured, Home shows the reminder until the deadline; the default 60 days leaves "
            "time to set one up."
        ),
        options=(
            level(
                "1-365 days",
                "Show the reminder this many days ahead while your AcoustID user API key is "
                "not stored.",
            ),
            level("More days", "Begin showing the reminder earlier."),
        ),
        default=(
            "60 days before the deadline, leaving time to copy your user API key from "
            "acoustid.org's API key page."
        ),
        interactions=(
            "The Refresh button reads the current Home facts on demand. The reminder ends once "
            "AcoustID user API key reads Set."
        ),
        when_to_change="Set a longer interval if you want more time to arrange the key.",
        safety=_HOME_SAFETY,
        example=(
            "Set 30 days to see the reminder in the last 30 days before the deadline when "
            "your AcoustID user API key is still missing."
        ),
        row_only=True,
    ),
    "home_fpcalc_minimum_version": SettingDetails(
        decides=(
            "An fpcalc below this major.minor.patch number gets an update reminder on Home, while "
            "one at or above it shows just its version; the default is 1.6.2, the recommended "
            "Chromaprint version."
        ),
        options=(
            level(
                "Major.minor.patch",
                "An installed version below this number gets an update reminder.",
            ),
            level("At or above the minimum", "Home shows the version without an update reminder."),
        ),
        default="Version 1.6.2, the recommended Chromaprint version when this setting was added.",
        interactions="The Refresh button reads the current Home facts on demand.",
        when_to_change="Raise it if you use a newer version across your installations.",
        safety=_HOME_SAFETY,
        example=("If you set 1.6.0 and have 1.5.1 installed, Home suggests updating fpcalc."),
        row_only=True,
    ),
    "theme": SettingDetails(
        decides=(
            "Midnight draws dark surfaces with light text and an indigo accent, Daylight the "
            "reverse, and Follow Windows switches between them as Windows changes mode. Both "
            "themes come from the same design tokens, so every state, "
            "write control and focus ring keeps its colour and meaning in either. Only the "
            "desktop application reads it; the top bar's theme switch changes and saves the same "
            "setting at once, and Save settings applies it without a restart. The in-app "
            "Documentation draws its diagrams and links in matching colours."
        ),
        options=(
            choice(
                "midnight",
                "Midnight",
                "Dark surfaces with light text and an indigo accent, whatever Windows uses.",
            ),
            choice(
                "light",
                "Daylight",
                "Light surfaces with dark text from the same design tokens, whatever Windows uses.",
            ),
            choice(
                "system",
                "Follow Windows",
                "Midnight while Windows is set to dark mode, Daylight while it is set to light "
                "mode (Windows Settings > Personalization > Colors > Choose your mode). A change "
                "in Windows switches the open window at once; when Windows does not say which "
                "mode it uses, Midnight shows.",
            ),
        ),
        default=(
            "Follow Windows for a new installation, so BeatNeat matches the rest of your "
            "desktop from the first start. An installation that has saved its settings keeps "
            "the theme it saved."
        ),
        example=(
            "With Follow Windows chosen and Windows set to light mode, the window opens in "
            "Daylight; switch Windows to dark mode in the evening and the open window changes to "
            "Midnight without a restart."
        ),
        interactions=(
            "Text size and Row height apply with the theme. Earlier versions offered System, "
            "the native Windows palette without BeatNeat's colours; a saved System choice "
            "now follows Windows instead, because only the token themes show which controls "
            "change files."
        ),
        when_to_change=(
            "Choose Midnight or Daylight to keep one palette whatever Windows uses, for example "
            "Daylight in a bright room; keep Follow Windows to match your other applications."
        ),
        safety=(
            "A display preference only: it changes no file, tag, decision or other setting, and it "
            "is never part of a preview. In every theme amber marks only the controls and "
            "summaries that change files."
        ),
    ),
    "startup_screen": SettingDetails(
        decides=(
            "Whether a list of startup steps shows while the desktop gets ready. By default it "
            "shows when the start is still running half a second after the launch."
        ),
        options=(
            choice("always", "Always", "Show the checklist at once whenever the desktop starts."),
            choice(
                "slow",
                "Only when startup is slow",
                "Show the checklist if the desktop is still getting ready half a second after "
                "the launch.",
            ),
            choice("never", "Never", "Keep the startup checklist hidden."),
        ),
        default=(
            "Only when startup is slow. The checklist appears when the start is still running "
            "half a second after the launch."
        ),
        example=(
            "When a database update takes a while, the checklist shows which step is running, "
            "and Cancel stops the start."
        ),
        interactions=(
            "The checklist uses the saved theme and text size. It appears before the database "
            "opens, so until then it follows a copy of these choices kept beside the database, "
            "which every saved change updates."
        ),
        when_to_change="Choose Always to inspect startup steps even on a fast start.",
        safety="BeatNeat still shows update and startup error notices with every choice.",
        row_only=True,
    ),
    "library_checkup": SettingDetails(
        decides="Whether the desktop checks saved library findings while no other job is running.",
        options=(
            choice(
                "idle_changes",
                "When idle, after library changes",
                "Refresh the checks whose saved library facts changed.",
            ),
            choice("never", "Never automatically", "Wait for Check again in Tools."),
        ),
        default="Tools updates saved counts after library changes when no other jobs are running.",
        example="After a scan changes the inventory, Tools refreshes its counts when jobs finish.",
        interactions="The desktop or the local background server saves the counts.",
        when_to_change="Choose Never automatically to control when the check runs.",
        safety="The check uses indexed library facts. Measuring audio stays a separate action.",
        row_only=True,
    ),
    "library_checkup_deep_schedule": SettingDetails(
        decides="Whether the background server runs a scheduled deep Library check-up.",
        options=(
            choice("off", "Off", "Only refresh saved facts in the ordinary check-up."),
            level("Sunday at a chosen hour", "Run the deeper read-only audits at that local hour."),
        ),
        default="Off. Tools runs the ordinary check-up according to its own setting.",
        example="Sunday at 03:00 lets the server check new or changed tracks overnight.",
        interactions=(
            "The server runs the job automatically. In a desktop with write access, Tools "
            "offers Check now when the deep check is due. Follow its progress in Activity."
        ),
        when_to_change="Choose an hour when the library and mirror folders are available.",
        safety=(
            "The audits may read audio and backups and contact configured Plex. "
            "They do not change music or Plex."
        ),
    ),
    "main_menu_form": menu_details(),
    "duplicates_menu_visibility": SettingDetails(
        decides="Whether Duplicates stays in the workspace menu when the queue is empty.",
        options=(
            choice(
                "when_needed", "Only when there's something to decide", "Keep the menu shorter."
            ),
            choice("always", "Always", "Keep Duplicates in the menu at all times."),
        ),
        default="The menu shows Duplicates when groups or past removals need a decision.",
        example="When you finish the last group, the menu updates after you leave Duplicates.",
        interactions="Open Duplicates from Tools or from a duplicate action in Library.",
        when_to_change="Choose Always if you open Duplicates regularly from the menu.",
        safety=(
            "This setting changes the menu display. Removal and restoration keep their previews."
        ),
    ),
    "navigation_history_scope": SettingDetails(
        decides=(
            "Every place you open records each workspace and each place opened inside it, such "
            "as a Settings group or a tool page, for the arrows at the left of the top bar, "
            "Alt+Left and Alt+Right (Cmd+[ and Cmd+] on a Mac) and the mouse's side buttons; "
            "Workspaces only records each workspace visit once."
        ),
        options=(
            choice(
                "places",
                "Every place you open",
                "Each workspace you open is a step, and so is each place you open inside one: a "
                "Settings group, a part of the guide, a tool page, Library's Albums view, a "
                "Review list, an Activity or Analytics tab. Back returns to each in turn, as a "
                "web browser returns to each page.",
            ),
            choice(
                "workspaces",
                "Workspaces only",
                "Each workspace visit is one step. Back returns to the workspace before, at the "
                "place you last had open in it.",
            ),
        ),
        default=(
            "Every place you open: what a web browser does, so Back undoes each move you made."
        ),
        example=(
            "From Library you open Settings, choose Covers and art, then Plex. With Every place "
            "you open, Back shows Covers and art, then the first group, then Library. With "
            "Workspaces only, Back goes straight to Library."
        ),
        interactions=(
            "Either way, a return shows the place as you left it: Library's filters and its "
            "Albums view, Review's list and state, the Settings group, the part of the guide. "
            "Going somewhere new after Back drops the steps Forward would have taken. The "
            "history keeps the last 50 steps and starts again each time BeatNeat opens. "
            "Leaving Settings with unsaved changes still asks first."
        ),
        when_to_change=(
            "Choose Workspaces only if you prefer Back to jump between workspaces and skip the "
            "places you looked at inside one."
        ),
        safety=(
            "Back and Forward only show places again: they never start a job, an audit or a "
            "write, never change a file, and never open or repeat a dialog or a confirmation."
        ),
    ),
    "tools_write_pilot_first": batch_details(),
    "font_size": SettingDetails(
        decides=(
            "At Medium the desktop shows 10-point body text, 22-point titles and 28-pixel "
            "Standard rows; Small multiplies them all by 0.9 and Large by 1.2, so more or fewer "
            "rows fit. Only the desktop application reads it, and Save settings applies it to the "
            "running application at once."
        ),
        options=(
            choice(
                "small",
                "Small · 9 pt",
                "0.9 times every style: 9-point body text, 19.8-point titles and 26-pixel "
                "Standard rows. The most rows on screen.",
            ),
            choice(
                "medium_small",
                "Medium small · 9.5 pt",
                "0.95 times every style: 9.5-point body text and 27-pixel Standard rows.",
            ),
            choice(
                "medium",
                "Medium · 10 pt",
                "The designed sizes: 22-point titles, 13-point headings, 10-point body text, "
                "9-point labels, 8.5-point captions and paths, and 28-pixel Standard rows.",
            ),
            choice(
                "medium_large",
                "Medium large · 11 pt",
                "1.1 times every style: 11-point body text and 31-pixel Standard rows.",
            ),
            choice(
                "large",
                "Large · 12 pt",
                "1.2 times every style: 12-point body text, 26.4-point titles and 34-pixel "
                "Standard rows. The easiest to read, fewer rows on screen.",
            ),
        ),
        default=(
            "Medium (10-point body text, 28-pixel rows), the sizes the workbench was designed at."
        ),
        interactions=(
            "Row height picks the row height at Medium; this factor then scales it, rounded "
            "up so text never clips. Applied together with Theme (`theme`)."
        ),
        when_to_change=(
            "Choose a larger size for easier reading or on a high-resolution screen, a smaller one "
            "to see more Library and Review rows at once."
        ),
        safety=(
            "Every size keeps selection targets and text clearance, and none changes a file, tag "
            "or decision."
        ),
        example=(
            "Choose Large to make the library easier to read. Fewer rows fit in the same window."
        ),
    ),
    "documentation_width": SettingDetails(
        decides=(
            "How wide running text can be in the full in-app guide. The guide uses the available "
            "room for tables, code examples and figures, and you can hide the contents list."
        ),
        options=(
            choice(
                "automatic",
                "Automatic",
                "Keep text comfortable and let tables use the available space.",
            ),
            choice(
                "comfortable", "Comfortable", "About 90 characters per line when there is room."
            ),
            choice("wide", "Wide", "About 140 characters per line when there is room."),
            choice("full", "Full window", "Use all available space for running text."),
        ),
        default=("Automatic keeps lines to about 90 characters even in a wide window."),
        when_to_change="Choose a shorter line for reading or a wider line to reduce scrolling.",
        interactions="Text size changes how many pixels a line of the same measure uses.",
        safety="This layout preference is saved with the desktop appearance settings.",
        example=("In a wide window, choose Wide for longer lines or Automatic for shorter lines."),
        row_only=True,
    ),
    "table_row_height_mode": SettingDetails(
        decides=(
            "How tall the rows of every table and list in the desktop are (Library, Review, "
            "Duplicates, Activity and the tools), separately from the text. The chosen "
            "height is the height at Medium text; the Text size factor then scales it, rounded "
            "up, so larger text never clips. Only the desktop application reads it, and Save "
            "settings applies it to the running application at once."
        ),
        options=(
            choice(
                "compact",
                "Compact · 24 px",
                "24-pixel rows at Medium text and below (27 at Medium large, 29 at Large): the "
                "most rows on screen, with the least space between them.",
            ),
            choice(
                "standard",
                "Standard · 28 px",
                "28-pixel rows at Medium text (26 at Small, 34 at Large): the workbench's "
                "designed density.",
            ),
            choice(
                "comfortable",
                "Comfortable · 32 px",
                "32-pixel rows at Medium text (29 at Small, 39 at Large): more space between "
                "rows for easier tracking across wide tables.",
            ),
            choice(
                "spacious",
                "Spacious · 36 px",
                "36-pixel rows at Medium text (33 at Small, 44 at Large): the largest pointer "
                "targets, fewer rows on screen.",
            ),
        ),
        default=(
            "Standard: 28-pixel rows at Medium text, the row height the workbench has always used."
        ),
        example=(
            "With Text size Large and Row height Compact, Library rows are 29 pixels tall: "
            "larger text in dense rows. With Text size Small and Row height Spacious they are "
            "33 pixels: small text with room between rows."
        ),
        interactions=(
            "Text size multiplies the chosen height. The row height never goes below what the "
            "text needs, and every row stays at least the 24-pixel pointer target."
        ),
        when_to_change=(
            "Choose Compact to see more rows at once, Comfortable or Spacious if rows are hard "
            "to follow or to hit with a pointer or a touch screen."
        ),
        safety=(
            "A display preference only: it changes no file, tag, decision or other setting, and "
            "it is never part of a preview."
        ),
    ),
    "reduced_motion": SettingDetails(
        decides=(
            "An accessibility preference that stops the desktop's non-essential motion: "
            "the moving chunk of every busy indicator (an indeterminate progress bar, for example "
            "while a preview, a search or a backup clean-up runs) and the sliding or fading of "
            "menus, list popups, tooltips and tool boxes. Only the desktop application reads it, "
            "at start and when Settings are saved; the Motion status row says which applies."
        ),
        options=(
            on(
                "Busy indicators stand still (Qt stops each style animation at its first frame) "
                "and menus, lists, tooltips and tool boxes open at once. Progress values, "
                "percentages and elapsed-time counters still update: they are information, not "
                "motion.",
            ),
            off(
                "Busy indicators move, and menus, lists and tooltips follow Windows' own "
                "animation settings (Settings > Accessibility > Visual effects).",
            ),
        ),
        default=(
            "Off: Windows' own animation settings already decide the menu and tooltip effects, "
            "and a moving busy indicator shows that a task is alive. Turn it on if motion on "
            "screen is uncomfortable for you."
        ),
        interactions=(
            "No other setting depends on it. Windows' Animation effects switch also stops the "
            "menu and tooltip effects whatever this value; only this setting stops the busy "
            "indicators."
        ),
        when_to_change=(
            "Turn it on if motion on screen is uncomfortable for you or you use reduced motion "
            "elsewhere."
        ),
        safety=(
            "A display preference only: it never changes files, tags, decisions or how an "
            "operation runs."
        ),
        example=(
            "Open a menu during a scan. The menu appears immediately and the scan count "
            "keeps updating."
        ),
    ),
    "diagnostics_enabled": SettingDetails(
        decides=(
            "Whether the desktop keeps a local diagnostic log: structured JSON lines in "
            "`beatneat.jsonl` in the application's log folder, rotated at 1 MiB by default with "
            "three older files kept. Only the desktop app configures it, at start and when "
            "Settings are saved. It records the desktop's start (version, Safe Mode) and close, "
            "every workflow activity Activity records (operation kind, event, file and "
            "message, including a recording that failed) and the names of the settings each "
            "Save changed."
        ),
        options=(
            on(
                "Those entries are written to the file after secret-looking fields (passwords, "
                "tokens, keys, credentials, cookies, authorization) are replaced by `<redacted>`; "
                "a saved setting is named, never its value.",
            ),
            off(
                "No diagnostic log file is written; an open log is closed when Settings are saved.",
            ),
        ),
        default=(
            "On: a redacted local log helps explain a problem afterwards and holds no secret "
            "values."
        ),
        interactions=(
            "Independent of the crash report kept after an unexpected error, and of Export Crash "
            "Report and Clear Local Report in the same group, which work either way. No other "
            "setting depends on it."
        ),
        when_to_change=(
            "Turn it off if you want no diagnostic file on this computer; keep it on while you "
            "investigate a problem."
        ),
        safety=(
            "The log stays on this computer and is redacted (it names the files an activity "
            "concerns, as Activity does); turning it on or off changes no media, tag, decision "
            "or other setting."
        ),
        example=(
            "With Diagnostics on, changing the theme records that you saved Theme. The "
            "entry leaves out which theme you picked."
        ),
    ),
    "diagnostics_file_kib": SettingDetails(
        decides="How large each local diagnostic file can grow before a new file starts.",
        options=log_size_options(),
        default="1024 KiB (1 MiB) per file, with three older files kept.",
        interactions="Applies only while Diagnostics is on. Existing files age out as usual.",
        when_to_change="Lower the limit to use less space, or raise it to investigate longer jobs.",
        safety="Preview log summaries leaves out names, paths, keys and settings. "
        "Keep the original files private.",
        example="At 512 KiB, four files take about 2 MiB once the older files rotate.",
    ),
    "responsiveness_monitor_enabled": SettingDetails(
        decides=(
            "Whether the desktop watches how quickly its window answers and writes down each "
            "time it did not. While it is on, a timer on the window's own thread ticks every "
            "20 ms and a watchdog thread looks just as often; when the window has not answered "
            "for longer than Responsiveness monitor: log stalls over, the watchdog notes where "
            "the program was (the window thread's code locations, sampled every 20 ms, and what "
            "the other threads were doing). When the window answers again it appends one line "
            "to `responsiveness.jsonl` in the application's Logs folder: when the stall started, "
            "how long it lasted and the most frequent code locations. The file is rotated at "
            "2 MiB with one older file kept. Only the desktop application reads this setting, "
            "at start and when Settings are saved."
        ),
        options=(
            on(
                "Each stall longer than the threshold is logged with its code locations; the "
                "monitor costs a timer tick every 20 ms and a watchdog thread that sleeps between "
                "looks.",
            ),
            off(
                "Nothing is watched and nothing is written; a monitor running stops when "
                "Settings are saved.",
            ),
        ),
        default=(
            "Off: the window answers quickly without it, and the log is only needed when "
            "something feels slow and the cause should be found."
        ),
        example=(
            "Opening Activity feels slow. Turn the monitor on, open Activity a few times, then "
            "send the latest lines of `responsiveness.jsonl`: each says, for example, that the "
            "window did not answer for 640 ms while it was building rows, and which code did it."
        ),
        interactions=(
            "Responsiveness monitor: log stalls over sets how long a stall must last. "
            "Independent of Diagnostics, which keeps its own log in the same folder."
        ),
        when_to_change=(
            "Turn it on while you look into a slow window, and off again when you are done."
        ),
        safety=(
            "It only watches: it never changes what the window does, a file, a tag, a decision "
            "or another setting. A line holds code locations (module, function and line) and "
            "times, never a file of your library, a value or a setting; the log stays on this "
            "computer. This computer's own setting: settings profiles do not carry it."
        ),
    ),
    "responsiveness_monitor_threshold_ms": SettingDetails(
        decides=(
            "How long the desktop window must not answer before the responsiveness monitor "
            "logs it. Read when the monitor starts and when Settings are saved."
        ),
        options=(
            level("100-199 ms", "Short pauses are logged too, including some you may not notice."),
            level("200 ms (default)", "A pause long enough to feel is logged."),
            level("201-5000 ms", "Only longer freezes are logged, so the log stays short."),
        ),
        default=(
            "200 ms: about when a click starts to feel slow; shorter pauses are many and seldom "
            "matter."
        ),
        interactions=("Used only while Responsiveness monitor is on."),
        when_to_change=("Lower it to find small hitches; raise it to log only real freezes."),
        safety=(
            "It only decides which pauses are written down; nothing else changes. This "
            "computer's own setting: settings profiles do not carry it."
        ),
        example=(
            "A 350 ms pause is recorded at the default threshold of 200 ms. Set the "
            "threshold to 500 ms and the same pause falls below it."
        ),
    ),
    "installer_download_retention_days": SettingDetails(
        decides=(
            "Once this many days pass with no new checkpoint, setup or Add or remove add-ons "
            "clears the staging at its next check, so the download starts again from zero."
        ),
        options=(
            level(
                "1 day",
                "Setup or Add or remove add-ons clears staging after a full day without a "
                "new checkpoint.",
            ),
            level(
                "Up to 3,650 days",
                "A longer period gives you more time to continue from saved bytes. Setup "
                "clears the staging when it next checks and the period has expired.",
            ),
        ),
        default="30 days. This gives you time to reopen setup after an interruption.",
        interactions="Add or remove add-ons can show and discard a matching saved download sooner.",
        example="After 30 days with no new checkpoint, setup starts the download from zero.",
        when_to_change=(
            "Use a shorter period to reclaim space sooner or a longer period to resume later."
        ),
        safety=(
            "Setup checks the full model size and SHA-256 before installation. Cleanup only "
            "clears the installer's validated staging files."
        ),
    ),
    "update_check_schedule": SettingDetails(
        decides=(
            "Daily asks GitHub at start once the last completed check is over 24 hours old and "
            "every 24 hours after; Weekly uses seven days, and Only when I check never asks on its "
            "own. The desktop application and the background server (`beatneat automation "
            "api`) each run the scheduled checks while they run; the check is the same as the "
            "explicit one (BeatNeat updates, Check now, `beatneat update-check`, Check for "
            "updates) and reads Releases to check. A check runs in the background: in the desktop "
            "it never blocks the window, a running job or a maintenance action (while one runs a "
            "due check waits and is tried again in five minutes) and it never shows a dialog; a "
            "server that is draining for a restart checks nothing. The last check, its result and "
            "the failures are kept per release channel in `update-check-state.json` in the "
            "application's data folder, shared by every BeatNeat process of this user, so a "
            "check one process completed is not repeated by another or after a restart. Update "
            "status (and `beatneat update-check --status`) reads that state without contacting "
            "GitHub. Every interface reads the same saved value; the settings update saves it."
        ),
        options=(
            choice(
                "on_request",
                "Only when I check",
                "No scheduled check: GitHub is contacted only when you press Check now "
                "in BeatNeat updates, run `beatneat update-check` or call Check for updates. "
                "The last result is still shown at start.",
            ),
            choice(
                "startup",
                "At each start",
                "One check shortly after each start of the desktop (about ten seconds after "
                "the window opens) or of the background server, unless a check already completed "
                "since that start; a failed one is retried with the backoff below until one "
                "completes. Nothing more while it runs.",
            ),
            choice(
                "daily",
                "Daily",
                "At start when the last completed check is older than 24 hours (or there was "
                "none), then every 24 hours while the desktop or the server runs. A check any "
                "process completed counts, an explicit one included.",
            ),
            choice(
                "weekly",
                "Weekly",
                "The same with seven days: at start when the last completed check is older "
                "than a week, then every seven days while running.",
            ),
        ),
        default=(
            "Daily: the update check runs on a schedule, not only when clicked, so that a new "
            "release is noticed without a manual check. Once a day is often enough to learn of "
            "a release within a day and costs one or two small requests to GitHub; a restart "
            "within the day does not check again."
        ),
        interactions=(
            "Releases to check decides which BeatNeat releases are reported. Network privacy "
            "governs music lookups. The BeatNeat version check contacts only GitHub's API "
            "(`api.github.com`). SQLite has a separate check on the same schedule. Neither "
            "sends library data. The GitHub token is optional. "
            "Without it a check is anonymous and sees the releases of a public repository. "
            "When GitHub answers 404 (a repository it does not show without a token, such as "
            "a private one) no release is visible, so a scheduled check reports nothing new "
            "until a token is stored. Storing or removing a token makes a scheduled check due "
            "at the next decision. Safe Mode (`--safe-mode`) runs no scheduled check. A "
            "failed scheduled check is retried after 15 minutes, doubling with every further "
            "failure up to six hours, and never before its regular time; one process never "
            "starts two scheduled checks within a minute. A newer release shows a notice in "
            "the activity strip and enables Release page. A refused GitHub token, a rate "
            "limit or a token that cannot be read is such a failure: the status line names "
            "the cause."
        ),
        when_to_change=(
            "Choose Only when I check if this computer must not contact GitHub on its own (an "
            "offline or tightly controlled machine); At each start or Weekly if you restart "
            "often or want fewer checks; keep Daily to hear of releases promptly."
        ),
        safety=(
            "BeatNeat announces new versions without downloading or installing them. "
            "SQLite updates can allow a source installation to update SQLite automatically. "
            "A BeatNeat installer is offered only for an immutable, final, digest-bound, "
            "attested release with the exact asset name, and opening it stays your choice "
            "(Release page); a pre-release is announced only. No file, tag, decision or "
            "database row of your library changes, no library data is sent, and the background "
            "server's scheduler never takes the database writer lease."
        ),
        example=(
            "A daily check completes on Tuesday at 3 p.m. The next scheduled check is due "
            "Wednesday at 3 p.m. A manual check in between starts a new 24-hour interval."
        ),
    ),
    "update_check_releases": SettingDetails(
        decides=(
            "Which releases an update check reports, scheduled or explicit (Check for "
            "Verified Updates, `beatneat update-check`, whose `--releases` overrides it "
            "for one run, and Check for updates). BeatNeat publishes its public versions, "
            "from 0.9.0 on, as final GitHub releases, which GitHub's "
            "`/releases/latest` names, so both choices find them and can offer a verified "
            "installer. A GitHub pre-release is only ever announced, and only by the choice "
            "that includes pre-releases. Every interface reads the same saved value; the "
            "settings update saves it."
        ),
        options=(
            choice(
                "prerelease",
                "Pre-releases too (announced only)",
                "A check reads GitHub's newest releases (`/releases?per_page=20`) and reports "
                "the newest one by version that is not a draft. A newer final release needs "
                "the full verification below before its installer is offered. A newer "
                "pre-release is announced with its release page only (status "
                "`prerelease_available`): no installer is ever offered for it.",
            ),
            choice(
                "final",
                "Final releases only",
                "Only GitHub's `/releases/latest` is read: the newest final release, which "
                "gets the same verification before its installer is offered. Pre-releases are "
                "never reported.",
            ),
        ),
        default=(
            "Pre-releases too: you hear of test builds as well as final releases. Announcing "
            "a pre-release costs nothing in safety because it never gets an installer offer."
        ),
        interactions=(
            "Update checks decides when checks run; this decides what they report. Each "
            "choice keeps its own last result in the shared state, so changing it makes a "
            "check due for the new choice at the next scheduled decision. The BeatNeat "
            "version check contacts only GitHub's API. SQLite has a separate check. Neither "
            "uses Network privacy or sends library data. "
            "The GitHub token is optional for a public repository; when GitHub does not show "
            "the repository without a token (a private repository), either choice needs it: "
            "without it GitHub answers 404 on both the release list and `/releases/latest`, "
            "and the check reports that no release is visible. When a newer pre-release "
            "exists, a final release behind it is not reported here; choose Final releases "
            "only to hear of final releases alone."
        ),
        when_to_change=(
            "Choose Final releases only if you want to hear only of final, installable "
            "releases; keep Pre-releases too to hear of test builds as well."
        ),
        safety=(
            "The installer rule never changes: an installer is offered only for an immutable, "
            "final release whose exact Windows installer asset has a SHA-256 digest and a build "
            "attestation from this repository. BeatNeat releases are never downloaded or "
            "installed automatically. A release page is linked only when GitHub names this "
            "project's "
            "exact release page; versions are parsed strictly (x.y.z) and responses are size "
            "bounded."
        ),
        example=(
            "A newer release is available only as a pre-release. Pre-releases too offers "
            "its release page. Final releases only finds no update to report."
        ),
    ),
    "github_credential_ref": SettingDetails(
        decides=(
            "Where BeatNeat finds the optional GitHub token its update checks send: a "
            "keyring reference such as `keyring:beatneat/github`, never the token itself; "
            "the token is kept in the Windows Credential Manager. An anonymous check sees the "
            "releases of a public repository at GitHub's anonymous rate limit. A token raises "
            "that limit, and it is needed when GitHub does not show the repository without "
            "one (a private repository): GitHub then answers an anonymous check 'not found' "
            "(HTTP 404) and no release is visible, while a token with read access shows the "
            "releases to the check. Every update check uses it the same way, resolving the "
            "reference when the check runs: the desktop's scheduled checks and Check for "
            "Verified Updates, the background server's scheduled checks, Check for "
            "updates and `beatneat update-check`. The token to create, on GitHub under "
            "Settings > Developer settings > Personal access tokens > Fine-grained tokens: "
            "Repository access: Only select repositories with DanTheRealMan/beatneat alone "
            "(for an account with access to the repository) and Repository permissions: "
            "Contents: Read-only (releases need it) and Metadata: Read-only (added with it), "
            "no other permission; or, while the repository is public, Public repositories "
            "(read-only); in either case an expiry you choose. The desktop, CLI, HTTP API and "
            "MCP read the same saved reference; the settings update saves it."
            " Choose Test beside the stored token to check it. Like Check for updates, it runs "
            "whenever Safe Mode is off."
        ),
        options=(
            level(
                "Empty",
                "Update checks are anonymous: no Authorization header is sent. A public "
                "repository's releases are visible at GitHub's anonymous rate limit. When GitHub "
                "answers 404 (a private repository, or no release published yet), a check "
                "reports that no release is visible and suggests adding a token. Nothing else "
                "changes.",
            ),
            level(
                "A keyring reference",
                "Each check reads the token from the Windows Credential Manager when it runs "
                "and sends it as `Authorization: Bearer` on its requests to `api.github.com` "
                "(the release list or the latest release, and the attestation lookup there). "
                "A token that cannot be read (the credential store is unavailable, no token "
                "is stored for the reference, or the value is not a GitHub token), a token "
                "GitHub refuses (HTTP 401 or 403: replace it) and a rate limit are failures "
                "that name their cause in the status line, the CLI and Update status, and are "
                "retried with the update-check backoff; a configured token is never replaced "
                "by an anonymous check. Change… on the row asks for the token in a hidden "
                "field, stores it and fills in `keyring:beatneat/github` when the field is "
                "empty; save settings to use it. From a terminal: `uv run keyring set "
                "beatneat github`, then set the reference with changing Settings.",
            ),
            level(
                "Anything else",
                "Refused when the settings are saved, and by Change… with the same rule: "
                "a reference must have the form `keyring:<service>/<name>`, so "
                "`keyring:beatneat` alone is refused. Enter a token only in the Change… "
                "prompt. The save status explains an invalid reference.",
            ),
        ),
        default=(
            "None: the token is optional and belongs to your own GitHub account, so there is "
            "nothing to reference until you store one. Without it a check sends only the "
            "application's version in its User-Agent."
        ),
        interactions=(
            "Update checks decides when checks run and Releases to check what they report; "
            "this decides whether they authenticate, which raises GitHub's rate limit and "
            "lets them see a private repository's releases. Storing or removing the token "
            "(and saving) makes a scheduled check due at the next decision: a result checked "
            "the other way no longer counts. Update status reports `authenticated` (whether a "
            "token is configured) and the last result's `authenticated` (whether that check "
            "sent it). To remove it: Remove Token on this row removes the token from the "
            "Windows Credential Manager after a confirmation and clears the reference (then "
            "save settings); revoking the token on GitHub ends its use at once. Network "
            "privacy does not govern the update check, and Safe Mode runs no scheduled check."
        ),
        when_to_change=(
            "Set it when update checks reach GitHub's anonymous rate limit, or when the "
            "repository is not visible without a token (a private repository), so that checks "
            "can report new versions; replace the token when it expires or a check says it was "
            "refused; remove it when this computer should no longer hold it."
        ),
        safety=(
            "The token is never stored in settings, settings profiles (the reference is "
            "machine-local and never exported), the update-check state, diagnostics, crash "
            "reports or logs, and never shown; API responses say only whether a token is "
            "configured. It is sent only over HTTPS to `api.github.com` (an exact host match), "
            "never to another host and never on a redirect (update checks refuse redirects). "
            "A fine-grained, read-only token for this repository alone can read this repository "
            "(its contents, the source included, and its releases) and nothing else, and can "
            "change nothing (a Public repositories token reads only what is public anyway); "
            "BeatNeat reads only the releases. A program running under this "
            "Windows account can read the Credential Manager entry, so give the token an expiry "
            "and revoke one you no longer use. The installer rule is unchanged: an installer is "
            "offered only for an immutable, final, digest-bound, attested release, and nothing "
            "is downloaded or installed."
        ),
        example=(
            "An anonymous check cannot see a private release. After you choose a saved "
            "credential with read access to that repository, the next check can see the "
            "release."
        ),
    ),
}
