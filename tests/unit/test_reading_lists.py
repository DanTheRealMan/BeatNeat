"""The volunteer reading lists come from the reviewed contexts and the editable drafts."""

from __future__ import annotations

from dataclasses import replace
from gettext import GNUTranslations, NullTranslations
from io import BytesIO
from pathlib import Path

import pytest
from scripts import message_catalog as catalog


def test_reader_numbers_belong_to_contexts_not_wording_or_sort_order(tmp_path: Path) -> None:
    from scripts import reading_lists as lists

    index = tmp_path / "contexts.txt"
    index.write_text(
        "81 other home.apply_tip\n9 risk activity.covers.no_backup\n", encoding="utf-8"
    )
    entries = catalog.extract()
    choices = lists.read_selection(entries, index)
    assert choices == {"home.apply_tip": (81, "other"), "activity.covers.no_backup": (9, "risk")}
    name, message = entries["home.apply_tip"]
    entries["home.apply_tip"] = name, replace(message, text="Updated | [wording] & *meaning*.")
    output = lists.render("de", dict(reversed(entries.items())), choices, NullTranslations())
    assert output.index("| 9 |") < output.index("| 81 |")
    assert "| 81 | Updated &#124; &#91;wording&#93; &amp; &#42;meaning&#42;." in output
    assert lists.read_selection(entries, index) == choices


@pytest.mark.parametrize(
    "extra",
    [
        "1 risk activity.covers.no_backup",
        "2 other home.apply_tip",
        "2 risk unknown.message",
        "0 risk activity.covers.no_backup",
        "2 wrong activity.covers.no_backup",
        "2 other",
    ],
)
def test_ambiguous_or_retired_context_is_reported(tmp_path: Path, extra: str) -> None:
    from scripts import reading_lists as lists

    index = tmp_path / "contexts.txt"
    index.write_text(f"1 risk home.apply_tip\n{extra}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        lists.read_selection(catalog.extract(), index)


def test_new_settings_and_setup_labels_have_pages_and_prioritize_lost_undo() -> None:
    from scripts import reading_lists as lists

    assert lists.PAGE_FOR["settings"] == lists.PAGE_FOR["naming"]
    assert lists.PAGE_FOR["installer"] == lists.PAGE_FOR["setup"]
    selected = lists.read_selection(catalog.extract())
    for key in (
        "settings.choice.destination.permanent",
        "settings.choice.backup_strategy.database_history",
        "recover.free.undo_note",
    ):
        assert selected[key][1] == "risk"
    assert selected["review.queue.all_question"][1] == "other"


def test_actual_warnings_first_all_forms_and_remaining_page_counts() -> None:
    from scripts import reading_lists as lists

    entries = catalog.extract()
    selected = lists.read_selection(entries)
    for key in (
        "activity.covers.no_backup",
        "effect.lost",
        "tools.audio.trim.confirm",
        "tools.covers.picker.no_backup",
        "library.whole_copy",
        "library.whole_back",
        "library.whole_nocopy",
    ):
        assert selected[key][1] == "risk"
    assert "nav.home" not in selected
    assert "home.apply_tip" in selected
    for lang in catalog.LANGUAGES:
        path = catalog.SOURCES / "reading" / f"{lang}.md"
        assert path.stat().st_size < 500_000
        text = path.read_text(encoding="utf-8")
        rows = [line.split(" | ") for line in text.splitlines() if line.startswith("| ")]
        listed = [row for row in rows if row[0][2:].isdigit()]
        assert len(listed) == len(selected)
        assert all(len(row) == 3 for row in listed)
        numbers = [int(row[0][2:]) for row in listed]
        assert set(numbers) == {n for n, _ in selected.values()}
        priority = {n for n, tier in selected.values() if tier == "risk"}
        assert set(numbers[: len(priority)]) == priority
        pages = [row for row in rows if f"](../{lang}.po)" in row[0]]
        assert len(pages) == len(lists.PAGES)
        assert len(listed) + sum(int(row[1].removesuffix(" |")) for row in pages) == len(entries)
        source = (catalog.SOURCES / f"{lang}.po").read_text(encoding="utf-8")
        translations = GNUTranslations(BytesIO(catalog.compile_po(lang, source, entries)))
        key = "tools.audio.trim.confirm"
        _, msg = entries[key]
        row = next(row for row in listed if row[0] == f"| {selected[key][0]}")
        assert msg.text in row[1] and msg.plural in row[1]
        for n in (1, 2, 1_000_000):
            assert translations.npgettext(key, msg.text, msg.plural, n) in row[2]


def test_check_detects_missing_or_edited_list_without_overwriting(tmp_path: Path) -> None:
    from scripts import reading_lists as lists

    with pytest.raises(ValueError, match=r"de\.md"):
        lists.generate(tmp_path, write=False)
    assert not list(tmp_path.iterdir())
    lists.generate(tmp_path, write=True)
    path = tmp_path / "es.md"
    original = path.read_bytes()
    path.write_bytes(original + b"edited")
    with pytest.raises(ValueError, match=r"es\.md"):
        lists.generate(tmp_path, write=False)
    assert path.read_bytes() == original + b"edited"
    lists.generate(tmp_path, write=True)
    assert path.read_bytes() == original
