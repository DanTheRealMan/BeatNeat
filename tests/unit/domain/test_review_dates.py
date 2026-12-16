"""Review keeps file precision and offers conflicting dates from the same year."""

import pytest

from beatneat.domain.review_dates import keep_finer_date, review_date_choices


@pytest.mark.parametrize(
    ("current", "proposed", "evidence", "expected"),
    [
        ("1987-11-01", "1987", (), "1987-11-01"),
        ("1987-11-01", "1987-11", (), "1987-11-01"),
        ("1987-11-01", "1987", ("1987-12-01",), "1987-11-01"),
        ("1987-11-01", "1987-11", ("1987-11-03",), "1987-11-01"),
        ("1987-11-01", "1987", ("1987-11", "1992-02-03"), "1987-11-01"),
        ("1987-01-01", "1987", (), "1987"),
        ("1987-11-01", "1988", (), "1988"),
        ("1987-11-01", "1987-02-04", (), "1987-11-01"),
        ("1987-11-01", None, (), None),
        (None, "1987", (), "1987"),
    ],
)
def test_the_finer_file_date_stays_the_default_until_a_conflict_is_chosen(
    current: str | None, proposed: str | None, evidence: tuple[str, ...], expected: str | None
) -> None:
    assert keep_finer_date(current, proposed, evidence) == expected


def test_review_offers_the_file_date_first_then_each_conflicting_evidenced_date() -> None:
    assert review_date_choices(
        "1987-11-01", "1987-02-04", ("1987-11-03", "1987-11", "1988-01-01", "1987-02-04")
    ) == ("1987-11-01", "1987-02-04", "1987-11-03")


def test_review_offers_the_other_day_with_the_file_date_first() -> None:
    assert review_date_choices("1987-11-01", "1987", ("1987-12-01",)) == (
        "1987-11-01",
        "1987-12-01",
    )
