"""Regressions in the translation input must fail before a catalog is distributed."""

from __future__ import annotations

import pytest


def test_english_and_all_draft_catalogs_are_current() -> None:
    from scripts import message_catalog as checker

    first = checker.extract()
    assert first == checker.extract()
    assert checker.template(first) == checker.template(dict(reversed(first.items())))
    checker.check_catalogs(first)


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
