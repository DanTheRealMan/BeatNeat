"""Explanations of Settings > Plugins: whether reviewed plugins may run, who may install them,
developer mode, the plugin folder, the limits every plugin gets and what removing one does.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_NEVER = (
    "Plugins never write files, tags or the database, never see a credential the app stores, and "
    "nothing they propose is applied without your review: their proposals wait in Review with a "
    "plugin badge, and Full Auto, Approve all and Album mode leave them alone."
)
_OPERATIONS = "the plugin operations (`system.plugins.*`)"

DETAILS: dict[str, SettingDetails] = {
    "plugins_allowed": SettingDetails(
        decides=(
            "Whether any plugin may run on this computer, for every plugin and for "
            + _OPERATIONS
            + ". A plugin is a signed package of WebAssembly code that the project reviewed; it "
            "can add evidence, checks and reports and send proposals into Review."
        ),
        options=(
            choice(
                "off",
                "Off",
                "No plugin starts. Installed plugins stay installed and disabled, and their "
                "proposals stay in Review. You can still install, update and remove plugins.",
            ),
            choice(
                "reviewed",
                "Reviewed plugins only",
                "Plugins on the reviewed list (and, with developer mode on, plugins in "
                "development) can be enabled one by one. Enabling one checks its signature, its "
                "files and the reviewed list again.",
            ),
        ),
        default="Off, because plugins run code someone else wrote.",
        example=(
            "You install the reviewed Capital Letters Check. With Off it waits, disabled; with "
            "Reviewed plugins only you enable it and it may propose readable titles in Review."
        ),
        interactions=(
            "Each plugin's own Enabled state and its granted permissions decide what it may do; "
            "developer mode allows plugins in development. A settings profile never turns "
            "plugins on: this setting stays on this computer."
        ),
        when_to_change="Choose Reviewed plugins only when you want to use a reviewed plugin.",
        safety=_NEVER,
    ),
    "plugin_automation_installs": SettingDetails(
        decides=(
            "Whether scripts and AI assistants that use the automation interfaces may add or "
            "update a reviewed plugin here and widen what it may do. Each one still needs a "
            "preview that names the plugin, its version and every permission, and a "
            "confirmation bound to that preview, and each one is journaled."
        ),
        options=(
            on(
                "Automation clients with the full-access token can install, update and grant, "
                "exactly as the desktop can."
            ),
            off(
                "Automation clients may only list, read the journal, disable, revoke and remove; "
                "installs, updates and new grants are refused with a plain reason. The desktop "
                "can still do all of them."
            ),
        ),
        default=(
            "On, so every interface can do the same (full parity); turn it off when no "
            "automation client should add plugins on this computer."
        ),
        example=(
            "An MCP client asks to install a plugin. With this off it is told to use the "
            "desktop app; it can still disable or remove a plugin."
        ),
        interactions=(
            "Changed only here, in desktop Settings: the automation interfaces refuse to change "
            "it, so automation cannot turn it back on. Plugins allowed decides whether an "
            "installed plugin runs."
        ),
        when_to_change=(
            "Turn it off on a computer whose background server other programs reach, or when "
            "only you, at the desktop, should install plugins."
        ),
        safety=(
            "Whatever it says, an install or a grant always shows its preview first and is "
            "recorded in the plugin journal; taking power away (revoke, disable, remove) is "
            "never refused and needs no confirmation of its own. A revoke ends every "
            "confirmation a preview gave before it, so a later grant always needs a fresh "
            "preview. " + _NEVER
        ),
    ),
    "plugin_evidence_in_deep_research": SettingDetails(
        decides=(
            "Whether evidence a plugin's source supplies joins Deep Research's evidence for a "
            "track, always labelled with the plugin's name in Why this proposal."
        ),
        options=(
            on(
                "A granted source plugin's evidence is shown with research's, labelled with the "
                "plugin; it is never counted as a kind of evidence, so it never makes a field "
                "Confident."
            ),
            off("Plugin evidence stays out of Deep Research; plugins still propose into Review."),
        ),
        default="On: plugin sources feed Deep Research, each item named after its plugin.",
        example=(
            "A library catalogue plugin finds the album's release date. With this on, Why this "
            "proposal lists it under the plugin's name beside MusicBrainz's evidence."
        ),
        interactions=(
            "Needs Plugins allowed, an enabled source plugin and its network grant. The evidence "
            "confidence ignores plugin evidence whatever this says."
        ),
        when_to_change="Turn it off to keep research's evidence to the built-in sources.",
        safety=_NEVER,
    ),
    "plugins_developer_mode": SettingDetails(
        decides=(
            "For people who write plugins: the plugin manager may then install a plugin "
            "straight from its unpacked source, without the reviewed list's signature, marked "
            "as in development."
        ),
        options=(
            on(
                "A folder directly inside the development folder can be installed and run in "
                "place, with the same permissions, limits and review-only proposals, and an In "
                "development badge."
            ),
            off("Only signed plugins on the reviewed list can be installed and enabled."),
        ),
        default="Off: a plugin in development has no signature and nobody reviewed it.",
        example=(
            "You write a check in D:\\Plugins\\development\\my-check. With developer mode on, "
            "you install that folder and its proposals carry In development."
        ),
        interactions=(
            "Changed only here, in desktop Settings; a settings profile never turns it on. "
            "Plugins allowed must also be Reviewed plugins only for a plugin to run."
        ),
        when_to_change="Only while you write and test a plugin yourself.",
        safety=_NEVER,
    ),
    "plugin_folder": SettingDetails(
        decides=(
            "Where plugins are unpacked: installed packages, the development folder for "
            "developer mode and the removed folder, where a removed plugin's package is kept."
        ),
        options=(
            level("Empty", "The plugins folder in BeatNeat's data folder."),
            level(
                "A folder path",
                "That folder, for example D:\\Plugins. It must be outside every library folder "
                "and the recovery folder. An install is refused otherwise.",
            ),
        ),
        default="Empty: the data folder's plugins folder, private to your account.",
        example=(
            "With D:\\Plugins, a reviewed plugin unpacks to "
            "D:\\Plugins\\installed\\example-tag-tidy\\1.2.0, read-only."
        ),
        interactions="Developer mode reads its development folder here.",
        when_to_change="When the data folder's drive is small, or you keep tools elsewhere.",
        safety=(
            "Nothing in the folder is deleted: removing a plugin moves its package into the "
            "removed folder. " + _NEVER
        ),
    ),
    "plugin_proposals_per_run": SettingDetails(
        decides=(
            "A ceiling for each single run of a plugin: once it is reached, the rest of that "
            "run's suggestions are not stored, and the plugin journal says how many were left "
            "out."
        ),
        options=(
            level("1", "One proposal a run, for a plugin you are trying out."),
            level("5,000", "At most 5,000 proposals a run."),
        ),
        default="500, so that one run never floods Review with proposals.",
        example=(
            "A check finds 800 titles in capital letters: 500 wait in Review, and the journal "
            "notes the other 300."
        ),
        interactions=(
            "A plugin's reviewed limits and its own limits may only lower it; Proposals per day "
            "applies too."
        ),
        when_to_change="Raise it for a plugin you trust that works on large libraries.",
        safety=_NEVER,
    ),
    "plugin_proposals_per_day": SettingDetails(
        decides=(
            "A rolling ceiling over the last day for each plugin, across all its runs: once it "
            "is reached, further suggestions are not stored and the plugin journal records it."
        ),
        options=(
            level("1", "One proposal in any 24 hours."),
            level("20,000", "At most 20,000 proposals in any 24 hours."),
        ),
        default="2,000, about a day's careful review at most for one plugin.",
        example="After 2,000 proposals today, a plugin's next run stores none until tomorrow.",
        interactions="Proposals per run, the reviewed limits and the plugin's own limits.",
        when_to_change="Lower it if plugin proposals tire you; raise it for a trusted plugin.",
        safety=_NEVER,
    ),
    "plugin_batch_time_limit_seconds": SettingDetails(
        decides=(
            "How long one batch of a plugin may take in all before it is stopped: starting the "
            "plugin, every step it runs and every request the app makes for it share this one "
            "deadline. Its unfinished tracks are reported as failed, never as no problems found."
        ),
        options=(
            level("5 s", "The shortest deadline, for quick checks."),
            level("600 s", "The longest deadline, for slow sources and large reports."),
        ),
        default="60 s, enough for 50 tracks of a typical check.",
        example="A source waiting on a slow catalogue stops after 60 s and its batch is failed.",
        interactions="A plugin's reviewed limits and its own limits may only lower it.",
        when_to_change="Raise it on a slow computer; lower it to keep runs short.",
        safety=_NEVER,
    ),
    "plugin_memory_limit_mb": SettingDetails(
        decides=(
            "How much memory one plugin may use in all while it runs: every memory its "
            "component creates shares it, and its sandboxed process is held to it as well."
        ),
        options=(
            level(
                "256 MB",
                "The smallest cap: a plugin over it is stopped. A Python plugin needs about this "
                "much to start.",
            ),
            level("2,048 MB", "The largest cap, for large reports."),
        ),
        default="512 MB, enough for a component that carries Python.",
        example="A report building a large table stops at 512 MB and its batch is failed.",
        interactions="A plugin's reviewed limits and its own limits may only lower it.",
        when_to_change="Raise it for a large report on a computer with memory to spare.",
        safety=_NEVER,
    ),
    "plugin_cpu_limit_percent": SettingDetails(
        decides=(
            "A hard ceiling on the plugin-host process while a plugin runs, so a busy plugin "
            "never slows the app or the rest of the system."
        ),
        options=(
            level("10 %", "The smallest share; a plugin runs slowly but never in your way."),
            level("100 %", "No cap beyond the lower priority every plugin runs at."),
        ),
        default="50 %, half of the computer's processors.",
        example="A check that loops hard uses half the processors until its batch time runs out.",
        interactions=(
            "Time per batch still stops a slow batch; on Linux the cap holds where a systemd "
            "user scope is available, otherwise the lower priority does."
        ),
        when_to_change="Lower it if plugins make the computer sluggish; raise it for speed.",
        safety=_NEVER,
    ),
    "plugin_removal_proposals": SettingDetails(
        decides=(
            "Whether removing a plugin, from Settings or automation, also takes back the "
            "changes it suggested that you have not decided on yet; its history stays either "
            "way."
        ),
        options=(
            choice(
                "withdraw",
                "Withdraw its waiting proposals",
                "They leave Review and stay in the history; a track that only waited for them "
                "leaves Review too.",
            ),
            choice(
                "keep",
                "Keep them",
                "They stay in Review with the plugin badge, for you to approve or reject.",
            ),
        ),
        default="Withdraw, so nothing from a plugin you removed stays waiting.",
        example=(
            "You remove a check with 40 waiting proposals: with Withdraw they leave Review; with "
            "Keep they wait for you."
        ),
        interactions=(
            "Approved proposals and changes you already applied stay as they are, with their Undo."
        ),
        when_to_change="Choose Keep when you remove a plugin but still want its open proposals.",
        safety=(
            "Removing a plugin never deletes anything: its package moves to the plugin folder's "
            "removed folder and its journal stays. " + _NEVER
        ),
    ),
}
