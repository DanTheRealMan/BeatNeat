"""0.8.1: the release-label rewrite keeps the lines' structure across a break.

Example (the 0.8.0 bump): ``scripts/release_labels.py --write`` joined an MCP
docstring's two lines (``(0.7.100,`` / ``unreleased: duplicates_run_id, ...``) into one of 157
characters, which failed ruff E501; the label's second form dropped the break with its
indentation whenever punctuation other than ``,``/``;``/``)`` or a word followed the label.
Across a docstring's or a comment's line break the punctuation now moves up to the version, the
label's separator comma goes and the break stays; no line grows past the longest one it came
from plus the punctuation that moved.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.release_labels import rewrite, stale_labels

CURRENT = "0.8.0"
PATH = Path("example.py")
INDENT = " " * 8
EM_DASH = "—"


def test_public_release_notice_can_be_retired_without_changing_the_version() -> None:
    from scripts import release_labels

    import beatneat

    readme = (release_labels.ROOT / "README.md").read_text(encoding="utf-8")
    notice = release_labels.release_notice()
    if beatneat.RELEASE_STAGE:
        assert notice and notice in readme.split("## Contents", 1)[0]
        assert beatneat.RELEASE_STAGE in notice
        assert "on a copy" in notice and "[report for help](SUPPORT.md)" in notice
    else:
        assert not notice
    assert beatneat.__version__ == release_labels.pyproject_version()
    assert release_labels.with_release_notice(readme, notice) == readme
    retired = release_labels.with_release_notice(readme, "")
    assert not notice or notice not in retired
    assert release_labels.with_release_notice(retired, notice) == readme
    with pytest.raises(ValueError):
        release_labels.with_release_notice(readme + readme, notice)


def test_issue_form_requests_the_reviewed_report_and_installation_method() -> None:
    root = Path(__file__).resolve().parents[2]
    bug = (root / ".github/ISSUE_TEMPLATE/bug_report.md").read_text(encoding="utf-8")
    assert "BeatNeat version" in bug and "Installation method" in bug
    assert "Make a report…" in bug and "Save the report…" in bug
    assert "preview" in bug and "raw logs" in bug
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "Linux and macOS have automated checks only" in readme


def _lines(*lines: str, prefix: str = INDENT) -> str:
    return "\n".join(prefix + line for line in lines)


PRODUCTION_BEFORE = _lines(
    '"""Read-only: the user-data carries of duplicate removals and restores (0.7.100,',
    "unreleased: duplicates_run_id, a removal's run_id or a planned run's batch_run_id,",
    'lists the carries of every removal run it names)."""',
)
PRODUCTION_AFTER = _lines(
    '"""Read-only: the user-data carries of duplicate removals and restores (0.7.100:',
    "duplicates_run_id, a removal's run_id or a planned run's batch_run_id,",
    'lists the carries of every removal run it names)."""',
)
COMMENT_BEFORE = _lines(
    "Read-only: the user-data carries of duplicate removals and restores (0.7.100,",
    "unreleased: duplicates_run_id, a removal's run_id or a planned run's batch_run_id,",
    "lists the carries of every removal run it names).",
    prefix=INDENT + "# ",
)
COMMENT_AFTER = _lines(
    "Read-only: the user-data carries of duplicate removals and restores (0.7.100:",
    "duplicates_run_id, a removal's run_id or a planned run's batch_run_id,",
    "lists the carries of every removal run it names).",
    prefix=INDENT + "# ",
)

# (before, after, the punctuation that moved up to the version's line)
PUNCTUATION_CASES = [
    ("(0.7.97,\n    unreleased: x)", "(0.7.97:\n    x)", ":"),
    ("0.7.97\n    unreleased. Next", "0.7.97.\n    Next", "."),
    ("0.7.97,\n    unreleased! x", "0.7.97!\n    x", "!"),
    (f"0.7.97,\n    unreleased {EM_DASH} x", f"0.7.97 {EM_DASH}\n    x", f" {EM_DASH}"),
    (f"0.7.97\n    unreleased{EM_DASH}x", f"0.7.97{EM_DASH}\n    x", EM_DASH),
    ("(0.7.97,\n    unreleased), and more", "(0.7.97),\n    and more", "),"),
    # A line the label (and its punctuation) ended goes.
    ("(0.7.97,\n    unreleased).\n    Next", "(0.7.97).\n    Next", ")."),
    ('"""x 0.7.97\n    unreleased."""', '"""x 0.7.97."""', '."""'),
    ("# x 0.7.97,\n# unreleased: y", "# x 0.7.97:\n# y", ":"),
]
WORD_CASES = [
    ("0.7.97\n    unreleased and x", "0.7.97\n    and x"),
    ("0.7.97,\n    unreleased and x", "0.7.97\n    and x"),
    ("# fixed in 0.7.97,\n# unreleased since y", "# fixed in 0.7.97\n# since y"),
    ("(0.7.97,\n    unreleased (part B))", "(0.7.97\n    (part B))"),
]
# The first form, "(unreleased)", across a text break.
CLOSE_CASES = [
    ("0.7.97\n    (unreleased): x", "0.7.97:\n    x", ":"),
    ("# a 0.7.97\n# (unreleased). Next", "# a 0.7.97.\n# Next", "."),
    ("(0.7.95\n    (unreleased)): y", "(0.7.95):\n    y", "):"),
    ("0.7.97\n    (unreleased)\n    next", "0.7.97\n    next", ""),
    ("`0.7.97`\n    (unreleased)! x", "`0.7.97`!\n    x", "!"),
]
# The cases test_v0769_interface_parity.py pins (string literal breaks among them).
PARITY_CASES = {
    "0.7.97 (unreleased) part B: x": "0.7.97 part B: x",
    "(0.7.97 (unreleased)).": "(0.7.97).",
    "0.7.97 (unreleased, ruling cl): x": "0.7.97 (ruling cl): x",
    "0.7.96 (unreleased; follow-up f): x": "0.7.96 (follow-up f): x",
    "Read-only (0.7.97, unreleased, part B; x)": "Read-only (0.7.97, part B; x)",
    "saved run (0.7.96, unreleased).": "saved run (0.7.96).",
    "(0.7.94 unreleased, part B: A4)": "(0.7.94, part B: A4)",
    '"x 0.7.98 "\n        "(unreleased) part B: y"': '"x 0.7.98 "\n        "part B: y"',
    '"(0.7.95 "\n        "(unreleased)): y"': '"(0.7.95"\n        "): y"',
    "# a 0.7.96\n# (unreleased) part C: x": "# a 0.7.96\n# part C: x",
    "(0.7.94,\n        unreleased, part B; x)": "(0.7.94,\n        part B; x)",
    "`0.7.97` (unreleased) x": "`0.7.97` x",
    "0.7.99 (unreleased) part A": "0.7.99 (unreleased) part A",
}
TEXT_BREAK_CASES = [
    (before, after, moved) for before, after, moved in PUNCTUATION_CASES + CLOSE_CASES
] + [(before, after, "") for before, after in WORD_CASES]


def _longest(text: str) -> int:
    return max(len(line) for line in text.splitlines())


def _assert_released(before: str, after: str, moved: str = "") -> None:
    assert rewrite(before, CURRENT) == after, before
    assert not list(stale_labels(after, CURRENT, PATH)), after
    assert rewrite(after, CURRENT) == after, after
    # No line grows past the longest one it came from plus the punctuation that moved.
    assert _longest(after) <= _longest(before) + len(moved), after


def test_the_production_docstring_keeps_its_lines() -> None:
    assert len(list(stale_labels(PRODUCTION_BEFORE, CURRENT, PATH))) == 1
    after = rewrite(PRODUCTION_BEFORE, CURRENT)
    assert after == PRODUCTION_AFTER
    assert after.count("\n") == PRODUCTION_BEFORE.count("\n")
    assert "unreleased" not in after
    assert _longest(after) <= 100
    _assert_released(PRODUCTION_BEFORE, PRODUCTION_AFTER, ":")


def test_a_comment_block_keeps_its_lines() -> None:
    after = rewrite(COMMENT_BEFORE, CURRENT)
    assert after == COMMENT_AFTER
    assert after.count("\n") == COMMENT_BEFORE.count("\n")
    assert "unreleased" not in after
    assert _longest(after) <= 100
    _assert_released(COMMENT_BEFORE, COMMENT_AFTER, ":")


@pytest.mark.parametrize(("before", "after", "moved"), PUNCTUATION_CASES)
def test_punctuation_after_the_label_moves_up_to_the_version(
    before: str, after: str, moved: str
) -> None:
    _assert_released(before, after, moved)


@pytest.mark.parametrize(("before", "after"), WORD_CASES)
def test_a_word_after_the_label_stays_on_its_line(before: str, after: str) -> None:
    _assert_released(before, after)


@pytest.mark.parametrize(("before", "after", "moved"), CLOSE_CASES)
def test_the_first_forms_close_across_a_text_break(before: str, after: str, moved: str) -> None:
    _assert_released(before, after, moved)


def test_the_first_forms_close_across_a_string_literal_break_is_kept() -> None:
    # Only text breaks take the punctuation up; string literals keep it in the next literal.
    _assert_released('"(0.7.95 "\n        "(unreleased)): y"', '"(0.7.95"\n        "): y"')
    _assert_released('"x 0.7.97 "\n    "(unreleased): y"', '"x 0.7.97"\n    ": y"')


@pytest.mark.parametrize(("before", "after", "moved"), TEXT_BREAK_CASES)
def test_crlf_text_keeps_its_line_breaks(before: str, after: str, moved: str) -> None:
    _assert_released(before.replace("\n", "\r\n"), after.replace("\n", "\r\n"), moved)


@pytest.mark.parametrize(
    "text",
    [
        "0.8.1\n    (unreleased): x",
        "(0.8.1,\n    unreleased: x)",
        "0.8.1\n    unreleased and x",
        _lines("restores (0.8.1,", "unreleased: duplicates_run_id, x"),
        '"(0.8.1, "\n    "unreleased)."',
    ],
)
def test_a_newer_version_is_left_untouched(text: str) -> None:
    assert rewrite(text, CURRENT) == text
    assert not list(stale_labels(text, CURRENT, PATH))
    assert list(stale_labels(text, "0.8.1", PATH))


def test_the_rewrite_is_idempotent() -> None:
    texts = [PRODUCTION_BEFORE, COMMENT_BEFORE, *PARITY_CASES]
    texts += [before for before, _after, _moved in TEXT_BREAK_CASES]
    for text in texts:
        once = rewrite(text, CURRENT)
        assert rewrite(once, CURRENT) == once, text
    # Every case at once, in one text.
    joined = "\n\n".join(texts)
    once = rewrite(joined, CURRENT)
    assert rewrite(once, CURRENT) == once
    assert once == "\n\n".join(rewrite(text, CURRENT) for text in texts)


def test_the_parity_tests_cases_give_the_same_output() -> None:
    for before, after in PARITY_CASES.items():
        assert rewrite(before, "0.7.98") == after, before
        assert bool(list(stale_labels(before, "0.7.98", PATH))) is (before != after), before
        assert _longest(rewrite(before, "0.7.98")) <= _longest(before), before


def test_a_version_line_too_long_for_the_punctuation_keeps_it_in_front() -> None:
    # A version's line takes the punctuation only within its longest line or 100 characters.
    head = "    " + "x" * 89 + " 0.7.97"
    assert len(head) == 100
    _assert_released(f"{head}\n    (unreleased): y", f"{head}\n    : y")
    _assert_released(f"{head}\n    unreleased. Next", f"{head}\n    . Next")
    fits = "    " + "x" * 88 + " 0.7.97"
    _assert_released(f"{fits}\n    (unreleased): y", f"{fits}:\n    y", ":")


def test_string_literals_join_only_while_the_line_fits() -> None:
    _assert_released('"(0.7.97, "\n    "unreleased)."', '"(0.7.97)."')
    _assert_released('"x 0.7.97, "\n    "unreleased: y"', '"x 0.7.97: y"')
    _assert_released('"x 0.7.97, "\n    "unreleased and y"', '"x 0.7.97 and y"')
    # Joined, these would pass 100 characters: the literals stay apart.
    head = '        "' + "x" * 80 + " (0.7.97, "
    tail = "unreleased). " + "y" * 20
    _assert_released(f'{head}"\n        "{tail}"', f'{head[:-2]}"\n        "). {"y" * 20}"')
    word = "unreleased and " + "y" * 20
    _assert_released(f'{head}"\n        "{word}"', f'{head[:-2]} "\n        "and {"y" * 20}"')
