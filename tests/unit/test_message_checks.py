"""Regressions in the translation input must fail before a catalog is distributed."""

from __future__ import annotations

import ast
import re
from collections import Counter
from gettext import GNUTranslations
from io import BytesIO
from pathlib import Path

import pytest


def test_english_and_all_draft_catalogs_are_current() -> None:
    from scripts import message_catalog as checker

    first = checker.extract()
    assert first == checker.extract()
    assert checker.template(first) == checker.template(dict(reversed(first.items())))
    checker.check_catalogs(first)


def test_no_text_takes_the_place_of_another() -> None:
    """The catalog sees only the last of two texts with one name: the first would show its words."""

    names: Counter[str] = Counter()
    keys: Counter[str] = Counter()
    for path in Path("src/beatneat/ui").glob("*messages*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            match node:
                case ast.Assign(
                    targets=[ast.Name(id=name)],
                    value=ast.Call(
                        func=ast.Name(id="Message"), args=[ast.Constant(value=str(key)), *_]
                    ),
                ):
                    names[name] += 1
                    keys[key] += 1
    assert len(keys) > 10_000
    assert [name for name, count in (names + keys).items() if count > 1] == []


def test_volunteer_reading_lists_are_current() -> None:
    from scripts import reading_lists

    reading_lists.generate(write=False)


@pytest.mark.parametrize(
    "bad",
    [
        lambda source: source.replace('msgstr[1] "', 'msgstr[8] "', 1),
        lambda source: source.replace('msgid "Welcome to BeatNeat"', 'msgid "Old"', 1),
        lambda source: source.replace("{n} Änderung anwenden", "Änderung anwenden", 1),
        lambda source: source.replace("{n} Änderung anwenden", "{n.path} Änderung anwenden", 1),
        lambda source: source.replace("Willkommen bei BeatNeat", "<b>Willkommen</b>", 1),
        lambda source: source.replace("Willkommen bei BeatNeat", "", 1),
        lambda source: source.replace("Willkommen bei BeatNeat", "{unexpected}", 1),
        lambda source: source.replace("msgctxt", "#, fuzzy\nmsgctxt", 1),
    ],
)
def test_bad_catalog_is_an_error(bad) -> None:
    from scripts import message_catalog as checker

    source = (checker.SOURCES / "de.po").read_text(encoding="utf-8")
    assert bad(source) != source
    with pytest.raises(ValueError):
        checker.compile_po("de", bad(source), checker.extract())


@pytest.mark.parametrize(
    "code",
    [
        'if button.text() == "Keep": save()',
        "if words.WELCOME() == value: save()",
        "import beatneat.ui.review_messages as draft\nif draft.APPLY(): save()",
        "label: str = words.APPLY()\nif label == 'Apply': save()",
        "if gettext('Apply') == label: save()",
        "if _('Apply') == label: save()",
        "label = button.text()\nif label in actions: save()",
        "actions[button.text()]()",
        "match menu.currentText():\n    case 'Undo': save()",
        "if window.tr('Yes') == label: save()",
    ],
)
def test_choice_by_caption_is_an_error(code: str) -> None:
    from scripts.message_inventory import findings

    assert any(item.kind == "choice" for item in findings(code))


def test_data_roles_are_stable_and_literal_display_text_is_accounted_for() -> None:
    from scripts.message_inventory import findings

    found = findings('if menu.currentData() == "yes": button.setText("Yes")')
    assert [(item.kind, item.line) for item in found] == [("literal", 1)]
    assert not findings("button.setText(words.WELCOME())")
    assert [item.purpose for item in findings('show_notice("question", owner, title, "Go?")')] == [
        "question"
    ]
    assert [item.purpose for item in findings('show_notice("tray", icon, title, "Ready")')] == [
        "showMessage"
    ]
    assert not findings('show_notice("information", owner, title, words.WELCOME())')


@pytest.mark.parametrize(
    ("extension", "source", "kind"),
    [
        (".html", '<input aria-label="Apply changes">', "literal"),
        (".html", '<button id="save">Apply</button>', "literal"),
        (".js", 'banner.textContent = "Saved";', "literal"),
        (".js", 'if (button.textContent === "Undo") { save(); }', "choice"),
        (".ps1", 'Read-Host "Are you sure?"', "literal"),
        (".iss", 'MsgBox("Install now?", mbConfirmation, MB_YESNO);', "literal"),
        (".py", 'print("Set up BeatNeat")', "literal"),
        (
            ".py",
            "from beatneat.ui import review_messages as draft\nif draft.APPLY(): save()",
            "choice",
        ),
        (
            ".py",
            "from beatneat.ui.review_messages import APPLY as answer\nif answer() == x: save()",
            "choice",
        ),
    ],
)
def test_inventory_includes_other_displays_and_aliases(
    extension: str, source: str, kind: str
) -> None:
    from scripts.message_inventory import scan

    assert any(item.kind == kind for item in scan(extension, source))


def test_existing_exceptions_have_locations_and_new_ones_fail(tmp_path) -> None:
    from scripts.message_inventory import check_inventory

    page = tmp_path / "src/beatneat/ui/page.py"
    page.parent.mkdir(parents=True)
    page.write_text('label.setText("Legacy")', encoding="utf-8")
    (tmp_path / "translations").mkdir()
    check_inventory(tmp_path, record=True)
    listed = list(check_inventory(tmp_path))
    assert len(listed) == 1
    assert "src/beatneat/ui/page.py:1" in listed[0]
    assert "setText" in listed[0]
    page.write_text('label.setText("Another")', encoding="utf-8")
    with pytest.raises(ValueError, match=r"page\.py"):
        check_inventory(tmp_path)


@pytest.mark.parametrize(
    "module",
    [
        "tray",
        "tray_health",
        "tray_panel",
        "tray_logs",
        "writer_lease_controller",
        "writer_handover",
        "writer_takeover",
        "writer_takeover_dialog",
        "writer_handover_dialog",
        "writer_handover_settings",
        "install_offers",
        "database_size",
        "data_move",
        "recovery_check_dialog",
        "free_recovery_space",
        "interrupted_stage_dialog",
        "unreadable_files_dialog",
        "unreadable_flow",
        "artist_images_dialog",
        "tag_import_dialog",
        "acoustid_link_dialog",
        "saved_views_dialog",
        "settings_captions",
    ],
)
def test_desktop_dialogs_use_messages(module: str) -> None:
    """A ledger refresh must never reintroduce English in these windows."""
    from scripts.message_inventory import _contains_words, findings

    source = Path("src/beatneat/ui", module + ".py").read_text(encoding="utf-8")
    # addItem's second argument is a stored value, independent of its caption.
    allowed = {"'BeatNeat'", "'OK'"}
    keys = {"'folder'", "'navidrome'", "'kodi'", "'plex'", "'path'", "'id'"}
    issues = [
        (item.line, item.purpose, item.expression)
        for item in findings(source)
        if item.kind == "literal"
        and item.expression not in allowed
        and not (item.purpose == "addItem" and item.expression in keys)
    ]
    # Also cover the local helpers and Qt overloads outside the shared inventory.
    captions = {
        "_button",
        "_combo",
        "_action",
        "addButton",
        "addRow",
        "setPlainText",
        "set_empty",
        "QListWidgetItem",
        "QTableWidgetItem",
        "setLabelText",
        "addItem",
    }
    if module != "acoustid_link_dialog":  # Its _label takes only an object name.
        captions.add("_label")
    for call in ast.walk(ast.parse(source)):
        if not isinstance(call, ast.Call):
            continue
        name = getattr(call.func, "id", getattr(call.func, "attr", ""))
        if name == "addTab":
            values = call.args
        elif name in {"QMessageBox", "show_notice"}:
            values = call.args[1:]
        elif name in captions:
            values = call.args[:1]
        else:
            continue
        for value in values:
            if _contains_words(value) and ast.unparse(value) not in allowed:
                issues.append((value.lineno, name, ast.unparse(value)))
    assert not issues


def test_writer_menu_uses_messages() -> None:
    from scripts.message_inventory import findings

    path = Path("src/beatneat/ui/design_system.py")
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    assert not [
        item
        for item in findings(source)
        if item.kind == "literal"
        and any(
            name in lines[item.line - 1]
            for name in (
                "give_back_action",
                "hand_writing_action",
                "take_over_writing_action",
                "stop_takeover_action",
            )
        )
    ]


def test_legacy_display_list_is_current() -> None:
    from scripts.message_catalog import ROOT
    from scripts.message_inventory import check_inventory

    assert check_inventory(ROOT)


def test_recording_legacy_text_cannot_excuse_a_translated_decision(tmp_path) -> None:
    from scripts.message_inventory import check_inventory

    page = tmp_path / "src/beatneat/ui/page.py"
    page.parent.mkdir(parents=True)
    (tmp_path / "translations").mkdir()
    page.write_text('name = words.APPROVE().strip()\nif name == "OK": save()', encoding="utf-8")
    with pytest.raises(ValueError, match="translated"):
        check_inventory(tmp_path, record=True)


def test_the_tool_files_declare_each_text_once_and_name_their_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import message_catalog as checker

    from beatneat.messages import Message
    from beatneat.ui import messages_tools_plex, messages_tools_shared, review_messages

    entries = checker.extract(everything=True)
    name, _message = entries["tools.page.scope"]
    assert name == "TOOL_PAGE_SCOPE"
    assert "#: src/beatneat/ui/messages_tools_shared.py:TOOL_PAGE_SCOPE\n" in checker.template(
        entries
    )
    assert review_messages.TOOL_PAGE_SCOPE is messages_tools_shared.TOOL_PAGE_SCOPE

    # The same name in two files would silently hide one of them.
    monkeypatch.setattr(
        messages_tools_plex,
        "TOOL_PAGE_SCOPE",
        Message("tools.page.other", "Other", "A second text with the same name."),
        raising=False,
    )
    with pytest.raises(ValueError, match="TOOL_PAGE_SCOPE"):
        checker.extract()


def test_a_new_tool_text_waits_for_its_translation_and_any_other_text_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import message_catalog as checker

    from beatneat.messages import Message
    from beatneat.ui import messages_tools_tags, review_messages

    new = Message("tools.example.new", "New words", "A tool text nobody translated yet.")
    monkeypatch.setattr(messages_tools_tags, "EXAMPLE_NEW", new, raising=False)
    monkeypatch.setattr(review_messages, "EXAMPLE_NEW", new, raising=False)
    assert "tools.example.new" in checker.waiting()
    assert "tools.example.new" not in checker.extract()
    assert "tools.example.new" in checker.extract(everything=True)
    checker.check_catalogs(checker.extract())

    # A text of review_messages.py itself never waits: its drafts are incomplete.
    monkeypatch.setattr(messages_tools_tags, "EXAMPLE_NEW", None)
    assert "tools.example.new" not in checker.waiting()
    with pytest.raises(ValueError, match="incomplete"):
        checker.check_catalogs(checker.extract())


def test_no_tool_text_waits_for_its_translation() -> None:
    """The release gate. A branch that adds tool texts in English only fails here, and only here,
    until the join has added the German, French and Spanish drafts."""

    from scripts import message_catalog as checker

    assert checker.waiting() == ()


# Names, and words a language shares with English. A new entry needs such a reason.
_SAME_IN = {
    "tools.list.servers_note": "de fr es",  # four products
    "tools.artist_names.field_album": "de",
    "analytics.label.various": "fr",
}


def _words(text: str) -> int:
    """How many real words a text has: no {field}, no number and no single letter."""

    return len(re.findall(r"[^\W\d_]{2,}", re.sub(r"\{\w+\}", " ", text)))


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_no_draft_repeats_the_english_sentence(language: str) -> None:
    """A placeholder in English counts as translated, so nothing else would ask for its words.
    A text that waits for its translation has no draft yet and is left out."""

    from scripts import message_catalog as checker

    entries = checker.extract()  # without the waiting ones
    source = (checker.SOURCES / f"{language}.po").read_text(encoding="utf-8")
    draft = GNUTranslations(BytesIO(checker.compile_po(language, source, entries)))
    same = []
    for context, (_name, message) in entries.items():
        english = message.plural or message.text
        if message.plural:
            words = draft.npgettext(context, message.text, message.plural, 2)
        else:
            words = draft.pgettext(context, message.text)
        if words == english and _words(english) >= 3 and language not in _SAME_IN.get(context, ""):
            same.append(context)
    assert same == []


def test_every_text_that_may_equal_the_english_still_exists() -> None:
    from scripts import message_catalog as checker

    assert set(_SAME_IN) <= set(checker.extract(everything=True))


def test_the_tool_files_are_message_files_for_the_inventory() -> None:
    from scripts.message_inventory import findings

    code = "from beatneat.ui import messages_tools_tags as texts\nif texts.APPLY() == x: save()"
    assert any(item.kind == "choice" for item in findings(code))
    assert not findings(
        "from beatneat.ui import messages_tools_audio as texts\nlabel.setText(texts.TRIM())"
    )
