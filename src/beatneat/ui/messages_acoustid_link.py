"""AcoustID browser approval and manual user key entry."""

from beatneat.messages import Message

_NOTE = "AcoustID browser approval and manual user key entry."

ACOUSTID_LINK_TITLE = Message("setup.acoustid_link.title", "Connect AcoustID account", _NOTE)

ACOUSTID_LINK_CONNECT = Message("setup.acoustid_link.connect", "Connect account…", _NOTE)

ACOUSTID_LINK_APPROVAL_TIP = Message(
    "setup.acoustid_link.approval_tip",
    "Get an AcoustID approval code and approve it in your browser.",
    _NOTE,
)

ACOUSTID_LINK_ENTER = Message("setup.acoustid_link.enter", "Enter a key…", _NOTE)

ACOUSTID_LINK_FAILED = Message(
    "setup.acoustid_link.failed", "Could not connect to AcoustID. Try again.", _NOTE
)

ACOUSTID_LINK_MANUAL = Message(
    "setup.acoustid_link.manual", "Enter your AcoustID user API key", _NOTE
)

ACOUSTID_LINK_KEY = Message("setup.acoustid_link.key", "AcoustID user API key", _NOTE)

ACOUSTID_LINK_PAGE = Message("setup.acoustid_link.page", "Open your API key page", _NOTE)

ACOUSTID_LINK_WEB = Message(
    "setup.acoustid_link.web", "Open your API key page at acoustid.org", _NOTE
)

ACOUSTID_LINK_BROWSER = Message(
    "setup.acoustid_link.browser", "Open {url} in your browser.", _NOTE, fields={"url": "text"}
)

ACOUSTID_LINK_PASTE = Message(
    "setup.acoustid_link.paste", "Paste your AcoustID user API key here.", _NOTE
)

ACOUSTID_LINK_SAVE = Message("setup.acoustid_link.save", "Save", _NOTE)

ACOUSTID_LINK_COPY = Message("setup.acoustid_link.copy", "Copy code", _NOTE)

ACOUSTID_LINK_APPROVE = Message("setup.acoustid_link.approve", "Open approval page", _NOTE)

ACOUSTID_LINK_NEW = Message("setup.acoustid_link.new", "Get a new code", _NOTE)

ACOUSTID_LINK_CANCEL = Message("setup.acoustid_link.cancel", "Cancel", _NOTE)

ACOUSTID_LINK_REQUEST = Message(
    "setup.acoustid_link.request", "Requesting an approval code from AcoustID…", _NOTE
)

ACOUSTID_LINK_CONNECTED = Message(
    "setup.acoustid_link.connected", "AcoustID account connected.", _NOTE
)

ACOUSTID_LINK_CLOSE = Message("setup.acoustid_link.close", "Close", _NOTE)

ACOUSTID_LINK_SIGN_IN = Message(
    "setup.acoustid_link.sign_in",
    "Sign in to AcoustID in your browser and approve this code.",
    _NOTE,
)

ACOUSTID_LINK_CODE = Message(
    "setup.acoustid_link.code", "AcoustID approval code {code}", _NOTE, fields={"code": "text"}
)

ACOUSTID_LINK_EXPIRES = Message(
    "setup.acoustid_link.expires", "Code expires in {time}", _NOTE, fields={"time": "text"}
)

ACOUSTID_LINK_OPEN = Message(
    "setup.acoustid_link.open",
    "Open the address below in your browser and approve this code.",
    _NOTE,
)

ACOUSTID_LINK_RETRY = Message("setup.acoustid_link.retry", "Try again", _NOTE)
