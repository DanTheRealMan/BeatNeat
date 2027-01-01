"""Starting choices for manual previews."""

from typing import NamedTuple, cast

from beatneat.messages import Message
from beatneat.ui import messages_settings as w
from beatneat.ui.setting_details.model import SettingDetails, choice, off, on


class Row(NamedTuple):
    field: str
    note: Message
    choices: tuple[tuple[str | int, Message | str], ...] = ()
    # What each choice does, in the same order.
    does: tuple[Message, ...] = ()
    terms: tuple[str, ...] = ()

    @property
    def label(self) -> Message:
        return cast(Message, getattr(w, self.field.upper()))

    @property
    def control(self) -> str:
        return (
            "tool"
            + "".join(word.title() for word in self.field.split("_")[1:])
            + ("ComboBox" if self.choices else "CheckBox")
        )


ROWS = (
    Row(
        "tool_sync_compare",
        w.TOOL_PREF_SYNC,
        (
            ("covers", w.TOOL_COVERS),
            ("tags", w.TOOL_TAGS),
            ("both", w.TOOL_BOTH),
            ("custom", w.TOOL_CUSTOM),
        ),
        (w.DOES_COVERS, w.DOES_TAGS, w.DOES_BOTH, w.DOES_CUSTOM),
    ),
    Row("tool_deep_after", w.TOOL_PREF_DEEP),
    Row(
        "tool_folder_depth",
        w.TOOL_PREF_DEPTH,
        (("here", w.TOOL_HERE), ("below", w.TOOL_BELOW), ("library", w.TOOL_LIBRARY)),
        (w.DOES_HERE, w.DOES_BELOW, w.DOES_LIBRARY),
    ),
    Row("tool_check_final_frames", w.TOOL_PREF_REPAIR),
    Row("tool_check_duration_header", w.TOOL_PREF_REPAIR),
    Row("tool_check_flac_rebuild", w.TOOL_PREF_REPAIR),
    Row("tool_check_mp4_container", w.TOOL_PREF_REPAIR),
    Row("tool_check_hidden_songs", w.TOOL_PREF_HIDDEN_SONGS),
    Row(
        "tool_trim_seconds",
        w.TOOL_PREF_TRIM,
        ((5, w.TOOL_LISTEN_FIVE), (10, w.TOOL_LISTEN_TEN), (20, w.TOOL_LISTEN_TWENTY)),
        (w.DOES_LISTEN_FIVE, w.DOES_LISTEN_TEN, w.DOES_LISTEN_TWENTY),
    ),
    Row(
        "tool_playlist_order",
        w.TOOL_PREF_ORDER,
        (
            ("as_listed", w.TOOL_LISTED),
            ("random", w.TOOL_SHUFFLED),
            ("field", w.TOOL_FIELD),
            ("key_and_energy", w.TOOL_SMOOTH),
        ),
        (w.DOES_LISTED, w.DOES_SHUFFLED, w.DOES_FIELD, w.DOES_SMOOTH),
    ),
)


def details(row: Row, translated: bool = True) -> SettingDetails:
    def text(msg: Message | str) -> str:
        if isinstance(msg, str):
            return msg
        return msg() if translated else msg.text

    use = cast(Message, getattr(w, "TOOL_USE_" + row.field.removeprefix("tool_").upper()))
    start = {
        "tool_check_hidden_songs": w.TOOL_START_HIDDEN_SONGS,
        "tool_sync_compare": w.TOOL_START_SYNC,
        "tool_playlist_order": w.TOOL_START_ORDER,
        "tool_deep_after": w.TOOL_START_DEEP,
        "tool_trim_seconds": w.TOOL_START_TRIM,
        "tool_folder_depth": w.TOOL_START_DEPTH,
    }.get(row.field, w.TOOL_START_REPAIR)
    decides, _, example = text(use).partition(". ")
    return SettingDetails(
        decides=decides + ".",
        options=tuple(
            choice(str(key), text(name), text(effect))
            for (key, name), effect in zip(row.choices, row.does, strict=True)
        )
        or (on(text(w.TOOL_ENABLED)), off(text(w.TOOL_DISABLED))),
        default=text(start),
        interactions=text(row.note).partition(". ")[2],
        example=example,
        when_to_change=text(w.TOOL_WHEN) + " " + text(w.TOOL_EXAMPLE),
        safety=text(w.TOOL_SAFETY),
    )


DETAILS = {row.field: details(row, False) for row in ROWS}
