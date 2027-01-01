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
    turned = dict(reversed(entries.items()))
    rows = lists._rows("de", turned, choices, NullTranslations())
    output = lists.render("de", turned, rows, lists.split([rows]))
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


def test_a_tool_text_gets_its_number_before_its_translation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import reading_lists as lists

    monkeypatch.setattr(lists, "waiting", lambda: ("tools.example.later",))
    entries = catalog.extract()
    index = tmp_path / "contexts.txt"
    index.write_text("1 risk home.apply_tip\n2 risk tools.example.later\n", encoding="utf-8")
    # The lists have no line for it yet: there is no draft to compare.
    assert lists.read_selection(entries, index) == {"home.apply_tip": (1, "risk")}
    later = entries | {"tools.example.later": entries["home.apply_tip"]}
    assert lists.read_selection(later, index)["tools.example.later"] == (2, "risk")
    # Its number is taken already, and it is listed once only.
    for extra in ("2 other home.backup_why", "3 risk tools.example.later"):
        index.write_text(f"1 risk home.apply_tip\n2 risk tools.example.later\n{extra}\n")
        with pytest.raises(ValueError, match="line 3"):
            lists.read_selection(entries, index)


def test_job_and_rename_undo_messages_have_reading_pages() -> None:
    from scripts import reading_lists as lists

    assert lists.PAGE_FOR["jobs"] == lists.PAGE_FOR["activity"]
    assert lists.PAGE_FOR["rename"] == lists.PAGE_FOR["tools"]


def test_new_settings_and_setup_labels_have_pages_and_prioritize_lost_undo() -> None:
    from scripts import reading_lists as lists

    assert lists.PAGE_FOR["settings"] == lists.PAGE_FOR["naming"]
    assert lists.PAGE_FOR["installer"] == lists.PAGE_FOR["setup"]
    assert lists.PAGE_FOR["startup"] == lists.PAGE_FOR["home"]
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
        "tools.audio.trim.confirm",
        "tools.covers.picker.no_backup",
        "library.whole_copy",
        "library.whole_back",
        "library.whole_nocopy",
    ):
        assert selected[key][1] == "risk"
    assert "nav.home" not in selected
    assert "home.apply_tip" in selected
    priority = {n for n, tier in selected.values() if tier == "risk"}
    folder = catalog.SOURCES / "reading"
    split = []
    for lang in catalog.LANGUAGES:
        paths = [folder / f"{lang}.md", *sorted(folder.glob(f"{lang}-*.md"))]
        rows, listed, parts = [], [], []
        for path in paths:
            assert path.stat().st_size < lists.PART_BYTES
            lines = path.read_text(encoding="utf-8").splitlines()
            here = [line.split(" | ") for line in lines if line.startswith("| ")]
            found = [row for row in here if row[0][2:].isdigit()]
            numbers = [int(row[0][2:]) for row in found]
            warnings = priority & set(numbers)
            assert set(numbers[: len(warnings)]) == warnings
            rows += here
            listed += found
            parts.append(set(numbers))
        assert len(listed) == len(selected)
        assert all(len(row) == 3 for row in listed)
        assert set.union(*parts) == {n for n, _ in selected.values()}
        split.append(parts)
        # The first part's table sends a reader with a number to the right part.
        table = [row for row in rows if f"]({lang}" in row[0]]
        assert len(table) == (len(paths) if len(paths) > 1 else 0)
        for row, path, numbers in zip(table, paths, parts, strict=False):
            assert f"]({path.name})" in row[0]
            ranges = [part.split("\u2013") for part in row[2].removesuffix(" |").split(", ")]
            named = {n for part in ranges for n in range(int(part[0]), int(part[-1]) + 1)}
            assert named & set.union(*parts) == numbers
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
    assert split[0] == split[1] == split[2]


def test_a_long_list_is_divided_between_pages_and_only_a_long_page_inside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts import reading_lists as lists

    monkeypatch.setattr(lists, "_BLOCK_BYTES", 100)
    home, review, library = list(lists.PAGES)[:3]
    short = {("risk", home): [(1, "x" * 30)], ("other", review): [(2, "x" * 30)]}
    long = {("risk", home): [(1, "x" * 60)], ("other", review): [(2, "x" * 60)]}
    assert len(lists.split([short])) == 1
    # One language needs two parts, so all have the same two.
    both = lists.split([short, long])
    assert [("risk", home) in part for part in both] == [True, False]
    assert ("other", review) in both[1]
    tall = {("risk", library): [(3, "x" * 90)], ("other", library): [(4, "x" * 90)]}
    parts = lists.split([tall])
    assert [i for i, part in enumerate(parts) for block in part if block in tall] == [0, 1]
    assert sorted(b for part in parts for b in part) == sorted(
        (tier, group) for group in lists.PAGES for tier in ("risk", "other")
    )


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
    # A part that a shorter list no longer needs is named, then removed.
    old = tmp_path / "fr-9.md"
    old.write_text("old", encoding="utf-8")
    with pytest.raises(ValueError, match=r"fr-9\.md"):
        lists.generate(tmp_path, write=False)
    lists.generate(tmp_path, write=True)
    assert not old.exists()
    lists.generate(tmp_path, write=False)
