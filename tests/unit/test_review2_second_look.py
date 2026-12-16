"""T0866-REVIEW-2, second look at 951bb51c2 (put into tests/unit/). Invented libraries only."""

from pathlib import Path

from tests.unit.test_review2_library_choice import (  # noqa: F401 - fixtures
    Families,
    _library,
    families,
    template,
)

from beatneat import data_folders
from beatneat.application import other_library


def test_a_damaged_other_library_does_not_keep_the_good_one_closed(
    template: Path,  # noqa: F811
    families: Families,  # noqa: F811
) -> None:
    """After "Ask me at the next start" every start stops, though the stored choice is clear."""
    legacy, current = families
    _library(template, current, changes=4)
    other = _library(template, legacy, changes=5)
    data_folders.remember_data_folder(legacy, current, current, reason="one_history")
    item = other_library.inspect_other(legacy, current)
    assert item is not None
    other_library.respond(item, ask=True)
    other.write_bytes(b"damaged" * 500)
    other_library.ask_if_free(legacy, current, lambda _: None)  # must not raise
    assert data_folders.choose_data_folder(legacy, current).path == current


def test_a_wal_cut_off_in_its_header_is_read_as_sqlite_reads_it(
    template: Path,  # noqa: F811
    families: Families,  # noqa: F811
) -> None:
    """A power cut can leave a few bytes. SQLite ignores them and finds every song."""
    legacy, current = families
    database = _library(template, legacy, changes=5)
    _library(template, current)
    Path(f"{database}-wal").write_bytes(b"\x37\x7f\x06")
    assert data_folders.choose_data_folder(legacy, current).path == legacy
