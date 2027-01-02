"""Setup offers, shortcut names and sign-in choices."""

from beatneat.messages import Message

_NOTE = "Setup offers, shortcut names and sign-in choices."

INSTALL_OFFERS_TITLE = Message(
    "setup.install_offers.title", "Give the shortcuts and the command the new name", _NOTE
)

INSTALL_OFFERS_RENAME = Message(
    "setup.install_offers.rename",
    (
        "BeatNeat can rename the app shortcuts and any server sign-in entry that guided "
        "setup manages. Setup removes its old commands. Use beatneat instead of mp3-cleaner "
        "and beatneat-setup instead of mp3-cleaner-setup. "
    ),
    _NOTE,
)

INSTALL_OFFERS_MAC = Message(
    "setup.install_offers.mac",
    "Open beatneat-addons.command instead of mp3-cleaner-addons.command. ",
    _NOTE,
)

INSTALL_OFFERS_UNCHANGED = Message(
    "setup.install_offers.unchanged", "Your settings and music stay as they are.", _NOTE
)

INSTALL_OFFERS_LATER_HINT = Message(
    "setup.install_offers.later_hint",
    (
        "You can also do this later in Settings > Updates and diagnostics > Diagnostics and "
        "maintenance."
    ),
    _NOTE,
)

INSTALL_OFFERS_ONE = Message(
    "setup.install_offers.one", "One AI app still starts the old command.", _NOTE
)

INSTALL_OFFERS_TWO = Message("setup.install_offers.two", "Two", _NOTE)

INSTALL_OFFERS_MANY = Message(
    "setup.install_offers.many",
    "{number} AI apps still start the old command.",
    _NOTE,
    fields={"number": "text"},
)

INSTALL_OFFERS_RECONNECT = Message(
    "setup.install_offers.reconnect",
    (
        "Switch to the beatneat command to reconnect. You can review the commands now or "
        "later in Settings > AI providers > AI apps."
    ),
    _NOTE,
)

INSTALL_OFFERS_REVIEW = Message("setup.install_offers.review", "Review earlier commands…", _NOTE)

INSTALL_OFFERS_LATER = Message("setup.install_offers.later", "Later", _NOTE)

INSTALL_OFFERS_BACK = Message("setup.install_offers.back", "Move back at next start…", _NOTE)

INSTALL_OFFERS_MOVE = Message(
    "setup.install_offers.move", "Move library data at next start…", _NOTE
)

INSTALL_OFFERS_FOLDERS = Message(
    "setup.install_offers.folders",
    "Review both folders at the next start. Nothing moves until you agree.",
    _NOTE,
)

INSTALL_OFFERS_CHECK = Message(
    "setup.install_offers.check", "Check the library folders and try again.", _NOTE
)

INSTALL_OFFERS_REOPEN = Message(
    "setup.install_offers.reopen",
    "Close BeatNeat and its server and apps. Reopen BeatNeat to review the move.",
    _NOTE,
)

INSTALL_OFFERS_SHORTCUTS = Message(
    "setup.install_offers.shortcuts", "Rename shortcuts and command…", _NOTE
)

INSTALL_OFFERS_NONE = Message(
    "setup.install_offers.none", "BeatNeat found no shortcuts or command to rename.", _NOTE
)

INSTALL_OFFERS_RENAMING = Message(
    "setup.install_offers.renaming", "The shortcuts and the command are being renamed.", _NOTE
)

INSTALL_OFFERS_UPDATING = Message(
    "setup.install_offers.updating", "Updating shortcuts and commands…", _NOTE
)

INSTALL_OFFERS_SIGN_IN_MENU = Message(
    "setup.install_offers.sign_in_menu", "BeatNeat at sign-in…", _NOTE
)

INSTALL_OFFERS_SIGN_IN = Message("setup.install_offers.sign_in", "BeatNeat at sign-in", _NOTE)

INSTALL_OFFERS_SAFE = Message(
    "setup.install_offers.safe", "Sign-in choices are unavailable in Safe Mode.", _NOTE
)

INSTALL_OFFERS_FINISH = Message(
    "setup.install_offers.finish",
    "Finish the open setup dialog before reviewing your sign-in choices.",
    _NOTE,
)

INSTALL_OFFERS_WAIT = Message(
    "setup.install_offers.wait", "Wait for setup to finish, then try again.", _NOTE
)

INSTALL_OFFERS_CHECKING = Message(
    "setup.install_offers.checking", "Checking your sign-in choices…", _NOTE
)

INSTALL_OFFERS_SAME = Message(
    "setup.install_offers.same", "Your sign-in choices are unchanged.", _NOTE
)

INSTALL_OFFERS_SAVING = Message(
    "setup.install_offers.saving", "Saving your sign-in choices…", _NOTE
)

INSTALL_OFFERS_USE = Message("setup.install_offers.use", "Use BeatNeat", _NOTE)

INSTALL_OFFERS_SAVED = Message(
    "setup.install_offers.saved", "Saved your choices for the next sign-in.", _NOTE
)

INSTALL_OFFERS_DONE = Message(
    "setup.install_offers.done", "Guided setup now uses the BeatNeat name.", _NOTE
)

INSTALL_OFFERS_KEPT = Message(
    "setup.install_offers.kept",
    " Left your changed shortcuts in place at {paths}.",
    _NOTE,
    fields={"paths": "text"},
)

INSTALL_OFFERS_FAILED = Message(
    "setup.install_offers.failed",
    "BeatNeat couldn't finish updating the shortcuts and command.",
    _NOTE,
)

INSTALL_OFFERS_UNVERIFIED = Message(
    "setup.install_offers.unverified", "BeatNeat couldn't verify your sign-in choices.", _NOTE
)

INSTALL_OFFERS_RETRY = Message(
    "setup.install_offers.retry", "Try again in Settings > Updates and diagnostics.", _NOTE
)
