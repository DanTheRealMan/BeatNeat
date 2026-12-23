"""Review in a browser answers busy by SQLite's result code, never by a word in the text."""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy.exc import OperationalError

from .conftest import Review

pytestmark = pytest.mark.allow_loopback


def _error(text: str, code: int | None) -> OperationalError:
    cause = sqlite3.OperationalError(text)
    if code is not None:
        cause.sqlite_errorcode = code  # type: ignore[attr-defined]
    return OperationalError("SELECT count(*) FROM inventory_records", {}, cause)


@pytest.mark.parametrize(
    ("text", "code", "status", "error"),
    [
        ("the reader waited too long", sqlite3.SQLITE_BUSY, 503, "busy"),
        ("a table is held by another read", sqlite3.SQLITE_LOCKED, 503, "busy"),
        ("database is locked", None, 503, "busy"),
        ("unable to open the busy share", sqlite3.SQLITE_CANTOPEN, 500, "failed"),
        ("no such column: locked", None, 500, "failed"),
    ],
)
def test_review_answers_busy_only_for_a_busy_database(
    review: Review,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    code: int | None,
    status: int,
    error: str,
) -> None:
    cookie, proof = review.sign_in()

    def counts(*_args: object, **_kwargs: object) -> object:
        raise _error(text, code)

    monkeypatch.setattr(review.runtime.model, "counts", counts)
    response = review.get("/review/api/counts?state=decide", cookie, proof)
    assert response.status_code == status
    assert response.json()["error"] == error
