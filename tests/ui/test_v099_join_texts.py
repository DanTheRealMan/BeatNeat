"""0.9.9: shared texts say what is true, and name a setting as Settings shows it."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QWidget
from tests.ui.test_v097_write_access_question import SERVER

from beatneat.config import UserSettings
from beatneat.messages import Message, load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui import settings_captions
from beatneat.ui.action_availability import ShownAction, WriterOffer
from beatneat.ui.decode_verify_dialog import DecodeVerifyPage
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
from beatneat.ui.settings_captions import field_caption, group_caption, section_caption
from beatneat.ui.settings_layout import GROUPS_BY_KEY, placement
from beatneat.ui.tool_catalog import TOOL_GROUPS
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_texts import tool_text
from beatneat.ui.tool_words import tool_description, tool_name
from beatneat.ui.v0798a_settings import PartA0798SettingsGroup
from beatneat.ui.write_access_question import WriteAccessAsk, WriteAccessDialogs


def _asked(action: str) -> str:
    ask = WriteAccessAsk(action, SERVER, WriterOffer.TAKE_OVER, can_switch=True, continues=True)
    return ask.text


def test_a_translated_question_leaves_out_an_action_named_in_english() -> None:
    assert _asked("approve").startswith("To approve, BeatNeat must write to the library. ")
    with using_catalog(load_catalog("pseudo")):
        plain = _asked("approve")
        assert "approve" not in plain and plain.startswith(words.WRITE_ASK_NEEDS_PLAIN())
        action = ShownAction(words.TOOL_PAGE_SWITCH_ACTION())
        assert _asked(action).startswith(words.WRITE_ASK_NEEDS(action=action))
        assert f"{SERVER.process_id}" in plain and "server" not in plain


def _tips(shell: ToolShell) -> dict[str, str]:
    chips = shell.header.touches.chips
    assert all(chip.accessibleDescription() == chip.toolTip() for chip in chips)
    return {chip.property("touch"): chip.toolTip() for chip in chips}


def test_the_sidecar_page_does_not_say_that_it_writes_music_files(qtbot) -> None:
    page = PlexSidecarsPage(lambda: None)
    qtbot.addWidget(page)
    tips = _tips(page)
    assert "one NFO file" in tips["files"] and "music files stay as they are" in tips["files"]
    assert "NFO file that is replaced" in tips["undo"]


def test_the_decode_check_says_that_only_its_replacement_writes(qtbot) -> None:
    owner = QWidget()
    qtbot.addWidget(owner)
    page = DecodeVerifyPage(owner)
    qtbot.addWidget(page)
    tips = _tips(page)
    assert tips["undo"]
    tip = tips["files"]
    assert "check changes nothing" in tip and "Replace from backup writes music files" in tip


# Every tool text that quotes the name of a setting. The first three also give the way to it.
_QUOTED: tuple[tuple[Message, str, str, bool], ...] = (
    (
        words.CREDITS_LEFT_GENRES_OFF,
        "credits_restore_genres",
        "Restore joined genres",
        True,
    ),
    (
        words.CREDITS_LEFT_COMMENT_OFF,
        "credits_restore_id3v1_comment",
        "Restore ID3v1 comments",
        True,
    ),
    (
        words.COPIED_COMMENTS_WHY_ONLY_OFF,
        "comment_frames_restore_trailer",
        "Restore the comment with a copied frame",
        True,
    ),
    (
        words.OTHER_FORMAT_WHY_LAYER_2,
        "approved_layer_ii_handling",
        "When an approved file is MPEG Layer II under .mp3",
        False,
    ),
    (
        words.ALBUM_DUPLICATES_FILE_OFF,
        "plex_various_artists_tag_authority",
        "Plex check: Various Artists albums",
        False,
    ),
    (
        words.PLEX_REPEATS_NOTE_FIRST,
        "plex_playlist_repeat_keep",
        "Which occurrence to keep",
        False,
    ),
    (
        words.PLEX_REPEATS_NOTE_LAST,
        "plex_playlist_repeat_keep",
        "Which occurrence to keep",
        False,
    ),
    (
        words.PLEX_REPEATS_BLOCK_SETTING,
        "plex_playlist_repeat_write_enabled",
        "Allow removing repeats from Plex playlists",
        False,
    ),
    (words.FOLDER_ART_COPY_OFF, "copy_shared_album_images", "Copy shared album images", False),
    (words.DETAIL_ALWAYS_HINT, "review_evidence_drawer", "Review evidence", True),
    (
        words.DUP_REFUSAL_USER_DATA_UNREADABLE,
        "duplicate_copies_carry_user_data",
        "Duplicate copies: user data",
        False,
    ),
)
# Every other text that quotes a button, a menu entry or a choice, with what it quotes.
_NAMED: tuple[tuple[Message, Message], ...] = (
    (words.ACTIVITY_STRIP_UPDATE_TIP, words.OPEN_RELEASE_PAGE),
    (words.DUP_REFUSAL_USER_DATA_UNREADABLE, words.SETTINGS_CHOICE_CARRY_BEST_EFFORT),
    (words.LIBRARY_APPLY_STAGE, words.ACTIVITY_AND_UNDO),
    (words.LIBRARY_CUSTOM_MORE, words.INSPECT_MORE_TAGS),
    (words.HOME_APPLY_TIP, words.SETTINGS_SWITCH_APPLY_AT_ONCE),
    (words.HOME_SHORTEN_TIP, words.SETTINGS_SWITCH_APPLY_AT_ONCE),
    (words.WRITE_ASK_YES, words.WRITE_ASK_YES_BUTTON),
    (words.WRITE_ASK_NO, words.WRITE_ASK_NO_BUTTON),
    (words.SETUP_PLEX_LATER, words.PLEX_SYNC_TEST),
    (words.SETUP_PLEX_NOTE, words.PLEX_SYNC_TEST),
    (words.BACKUPS_BY_SIZE, words.SETTINGS_CHOICE_BACKUP_COMPARE_DEPTH_HASHES),
)


def _skip_while_it_waits(*texts: Message) -> None:
    """A label and the text that quotes it can only agree once both are translated. That none is
    left without a translation is the task of ``test_no_tool_text_waits_for_its_translation``."""

    from scripts import message_catalog as checker

    if waits := {text.context for text in texts} & set(checker.waiting()):
        pytest.skip(f"waits for its translation: {', '.join(sorted(waits))}")


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
@pytest.mark.parametrize(
    ("text", "field", "english", "with_path"), _QUOTED, ids=[row[0].context for row in _QUOTED]
)
def test_a_quoted_setting_has_the_name_that_settings_shows(
    text: Message, field: str, english: str, with_path: bool, language: str
) -> None:
    item = placement(field)
    group = GROUPS_BY_KEY[item.group]
    label = settings_captions._FIELDS[field]
    assert label.text == english
    if language != "en":
        _skip_while_it_waits(text, label)
    with using_catalog(load_catalog(language)):
        name = field_caption(field, english)
        if with_path:
            section = section_caption(group.key, group.section(item.section))
            name = " > ".join((group_caption(group), section, name))
        assert name in text()


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
@pytest.mark.parametrize(("text", "label"), _NAMED, ids=[row[0].context for row in _NAMED])
def test_a_quoted_button_has_the_name_that_the_page_shows(
    text: Message, label: Message, language: str
) -> None:
    if language != "en":
        _skip_while_it_waits(text, label)
    with using_catalog(load_catalog(language)):
        assert label() in text()


@pytest.mark.parametrize("waits", [False, True])
def test_the_question_shows_the_buttons_that_its_text_names(qtbot, waits: bool) -> None:
    ask = WriteAccessAsk(
        "approve", SERVER, WriterOffer.TAKE_OVER, can_switch=True, continues=True, waits=waits
    )
    with using_catalog(load_catalog("de")):
        box = WriteAccessDialogs.build(None, ask)
        qtbot.addWidget(box)
        shown = {button.objectName(): button.text() for button in box.buttons()}
        assert shown["writeAccessKeepButton"] == "&Nein"
        assert waits or shown["writeAccessSwitchButton"] == "&Ja"


def test_every_word_of_the_tools_list_has_a_translation() -> None:
    """The list finds a text by its English words, so no code names the text: one that is taken out
    as unused shows in English in every language."""

    with using_catalog(load_catalog("pseudo")):
        untranslated = [
            english
            for group in TOOL_GROUPS
            for english, shown in (
                (group.name, tool_name(group.key, group.name)),
                (group.note, tool_text(group.note)),
                *((tool.name, tool_name(tool.key, tool.name)) for tool in group.tools),
                *((tool.what, tool_description(tool.key, tool.what)) for tool in group.tools),
            )
            if shown == english
        ]
    assert untranslated == []


def test_the_pages_show_the_names_that_other_texts_quote(qtbot) -> None:
    with using_catalog(load_catalog("pseudo")):
        rows = PartA0798SettingsGroup(UserSettings())
        carry = rows.controls["duplicate_copies_carry_user_data"]
        qtbot.addWidget(carry)
        choice = carry.itemText(carry.findData("carry_best_effort"))
        assert choice == words.SETTINGS_CHOICE_CARRY_BEST_EFFORT() != "Carry what can be carried"
        page = QWidget()
        qtbot.addWidget(page)
        form = QFormLayout(page)
        rows.add_rows(form)
        label = form.labelForField(carry)
        assert isinstance(label, QLabel) and label.text() == words.SETTINGS_FIELD_COPIES_USER_DATA()
