"""The Gemini result is handed to the browser once, directly from memory."""

from __future__ import annotations

from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from beatneat.application.gemini_result_page import OneTimeGeminiPage
from beatneat.domain.gemini_grounding import GroundedResult

pytestmark = pytest.mark.allow_loopback

SUGGESTIONS = (
    "<style>.chip {color: black}</style>\n"
    '<div><a class="chip" href="https://www.google.com/search?q=Example">'
    "Example &amp; recording</a></div>"
)


def test_gemini_page_serves_the_original_suggestions_once_without_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    before = tuple(tmp_path.iterdir())
    result = GroundedResult(
        "Answer <literal>\nAnother line",
        (("Catalogue", "https://example.org/release"),),
        SUGGESTIONS,
    )
    page = OneTimeGeminiPage(result)
    try:
        target = urlsplit(page.url)
        assert target.hostname == "127.0.0.1" and target.port not in {None, 8765}
        assert len(target.path) > 32 and "example" not in page.url.casefold()
        connection = HTTPConnection(target.hostname, target.port, timeout=3)
        try:
            connection.request("GET", target.path)
            reply = connection.getresponse()
            assert reply.status == 200
            assert reply.headers["Cache-Control"] == "no-store"
            assert reply.headers["Pragma"] == "no-cache"
            assert reply.headers["Referrer-Policy"] == "no-referrer"
            assert "script-src 'none'" in reply.headers["Content-Security-Policy"]
            content = reply.read()
            assert SUGGESTIONS.encode("utf-8") in content
            assert b"Answer &lt;literal&gt;\nAnother line" in content
            assert b"https://example.org/release" in content
        finally:
            connection.close()
        assert page.wait_closed(3)
        second = HTTPConnection(target.hostname, target.port, timeout=3)
        try:
            with pytest.raises(OSError):
                second.request("GET", target.path)
                second.getresponse()
        finally:
            second.close()
        assert tuple(tmp_path.iterdir()) == before
    finally:
        page.close()


def test_a_cancelled_page_is_closed_and_never_serves_the_result() -> None:
    page = OneTimeGeminiPage(GroundedResult("Grounded answer", (), SUGGESTIONS))
    page.close()
    assert page.wait_closed(3)


def test_the_browser_page_refuses_an_unexpected_host() -> None:
    page = OneTimeGeminiPage(GroundedResult("Grounded answer", (), SUGGESTIONS))
    target = urlsplit(page.url)
    connection = HTTPConnection(target.hostname, target.port, timeout=3)
    try:
        connection.request("GET", target.path, headers={"Host": "example.org"})
        response = connection.getresponse()
        assert response.status == 404
        assert b"Grounded answer" not in response.read()
        assert page.wait_closed(3)
    finally:
        connection.close()
        page.close()


@pytest.mark.parametrize(
    "extra",
    ["<script>window.alert(1)</script>", '<meta http-equiv="refresh" content="0">'],
)
def test_a_fragment_with_active_content_is_refused_without_rewriting_it(extra: str) -> None:
    with pytest.raises(ValueError, match="Search Suggestions"):
        OneTimeGeminiPage(GroundedResult("Grounded answer", (), SUGGESTIONS + extra))
